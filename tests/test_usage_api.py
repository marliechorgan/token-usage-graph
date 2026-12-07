"""Folding the two admin APIs' documented response shapes into census rows."""

from __future__ import annotations

from datetime import date

import pytest

from token_usage_graph import usage_api

# The example response from the Anthropic Usage and Cost Admin API reference.
ANTHROPIC_PAGE = {
    "data": [{
        "starting_at": "2025-08-01T00:00:00Z",
        "ending_at": "2025-08-02T00:00:00Z",
        "results": [{
            "account_id": "user_01",
            "api_key_id": "apikey_01",
            "cache_creation": {"ephemeral_1h_input_tokens": 40, "ephemeral_5m_input_tokens": 10},
            "cache_read_input_tokens": 200,
            "context_window": "0-200k",
            "inference_geo": "global",
            "model": "claude-opus-5",
            "output_tokens": 500,
            "server_tool_use": {"web_search_requests": 10},
            "service_tier": "standard",
            "uncached_input_tokens": 1500,
            "workspace_id": "wrkspc_01",
        }],
    }],
    "has_more": False,
    "next_page": None,
}

# The equivalent shape from the OpenAI Usage API.
OPENAI_PAGE = {
    "data": [{
        "start_time": 1_756_684_800,  # 2025-09-01T00:00:00Z
        "end_time": 1_756_771_200,
        "results": [{
            "object": "organization.usage.completions.result",
            "input_tokens": 1000,
            "input_cached_tokens": 400,
            "output_tokens": 250,
            "num_model_requests": 7,
            "model": "gpt-5.2",
        }],
    }],
    "has_more": False,
}


class TestAnthropic:
    def test_fold_keeps_every_token_bucket(self):
        rows = usage_api.anthropic_rows(usage_api.fold_anthropic(ANTHROPIC_PAGE["data"]))
        assert len(rows) == 1
        day, tool, _, model, kind, inp, writes, writes_1h, reads, output, total, calls = rows[0]
        assert (day, tool, model, kind) == ("2025-08-01", "anthropic-api", "claude-opus-5", "api-report")
        assert (inp, writes, writes_1h, reads, output, calls) == (1500, 50, 40, 200, 500, 1)
        assert total == 1500 + 50 + 200 + 500

    def test_fold_accumulates_across_pages(self):
        acc = usage_api.fold_anthropic(ANTHROPIC_PAGE["data"])
        usage_api.fold_anthropic(ANTHROPIC_PAGE["data"], acc)
        assert usage_api.anthropic_rows(acc)[0][10] == 2 * (1500 + 50 + 200 + 500)

    def test_missing_fields_default_to_zero(self):
        page = [{"starting_at": "2026-01-01T00:00:00Z", "results": [{"model": "claude-sonnet-5"}]}]
        assert usage_api.anthropic_rows(usage_api.fold_anthropic(page))[0][10] == 0


class TestOpenAI:
    def test_cached_input_is_separated_from_uncached(self):
        rows = usage_api.openai_rows(usage_api.fold_openai(OPENAI_PAGE["data"]))
        assert len(rows) == 1
        day, tool, _, model, kind, inp, _, _, reads, output, total, calls = rows[0]
        assert (tool, model, kind) == ("openai-api", "gpt-5.2", "api-report")
        assert day.startswith("2025-09-0")
        assert (inp, reads, output, calls, total) == (600, 400, 250, 7, 1250)

    def test_unknown_model_is_labelled_not_dropped(self):
        page = [{"start_time": 1_756_684_800, "results": [{"input_tokens": 5, "output_tokens": 1}]}]
        assert usage_api.openai_rows(usage_api.fold_openai(page))[0][3] == "unknown"


class TestRequests:
    def test_chunks_never_exceed_the_api_maximum(self):
        spans = list(usage_api.chunks(date(2026, 1, 1), date(2026, 5, 1)))
        assert spans[0][0] == date(2026, 1, 1) and spans[-1][1] == date(2026, 5, 1)
        assert all((end - start).days <= usage_api.CHUNK_DAYS for start, end in spans)
        assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))

    def test_dry_run_prints_requests_and_sends_none(self, capsys, monkeypatch):
        monkeypatch.setattr(usage_api, "http_get", lambda *a, **k: pytest.fail("no request may be sent"))
        usage_api.fetch_anthropic(date(2026, 1, 1), date(2026, 1, 5), "unused", dry_run=True)
        usage_api.fetch_openai(date(2026, 1, 1), date(2026, 1, 5), "unused", dry_run=True)
        out = capsys.readouterr().out
        assert usage_api.ANTHROPIC_URL in out and usage_api.OPENAI_URL in out
        assert "group_by" in out and "bucket_width=1d" in out

    def test_paging_follows_next_page_then_stops(self, monkeypatch):
        pages = [dict(ANTHROPIC_PAGE, has_more=True, next_page="page_2"), ANTHROPIC_PAGE]
        seen = []

        def fake_get(url, headers, timeout=60):
            seen.append(url)
            return pages[len(seen) - 1]

        monkeypatch.setattr(usage_api, "http_get", fake_get)
        rows = usage_api.fetch_anthropic(date(2026, 1, 1), date(2026, 1, 5), "key")
        assert len(seen) == 2 and "page=page_2" in seen[1]
        assert rows[0][10] == 2 * (1500 + 50 + 200 + 500)

    def test_credentials_are_never_printed(self, capsys, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_ADMIN_KEY", "sk-ant-admin01-SECRET")
        monkeypatch.setenv("OPENAI_ADMIN_KEY", "sk-admin-SECRET")
        usage_api.main(["--since", "2026-01-01", "--until", "2026-01-03", "--dry-run"])
        assert "SECRET" not in capsys.readouterr().out


def test_main_requires_a_key(capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_ADMIN_KEY", raising=False)
    monkeypatch.delenv("OPENAI_ADMIN_KEY", raising=False)
    assert usage_api.main(["--since", "2026-01-01"]) == 2
    assert "ADMIN_KEY" in capsys.readouterr().err
