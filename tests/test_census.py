"""The scanners: one count per API call, a corrected stats cache, and every other local source."""

from __future__ import annotations

import json
import os

from tests.conftest import CACHE_DAY, CLAUDE_CALL_TOKENS, CLAUDE_CALLS, DAY, GAP_DAY, STAMP

from token_usage_graph import census


def total(rows):
    return sum(row[10] for row in rows)


def rows_for(by_tool, tool, config=None):
    return [r for r in by_tool.get(tool, []) if config is None or r[2] == config]


class TestClaudeCode:
    def test_streamed_lines_are_counted_once(self, scan):
        _, summary, by_tool = scan
        rows = rows_for(by_tool, "claude-code", ".claude")
        transcript = [r for r in rows if r[4] == "transcript"]
        assert len(transcript) == 1
        assert transcript[0][11] == CLAUDE_CALLS
        assert transcript[0][10] == CLAUDE_CALLS * CLAUDE_CALL_TOKENS
        assert summary["claude_transcript_calls"] == CLAUDE_CALLS + 1  # + the second config directory

    def test_duplication_factor_is_measured_not_assumed(self, scan):
        _, summary, _ = scan
        assert summary["claude_line_duplication_factor_measured"]["claude-opus-5"] == 2.0

    def test_synthetic_turns_are_ignored(self, scan):
        _, _, by_tool = scan
        assert all(row[3] != "<synthetic>" for row in by_tool["claude-code"])
        assert total(by_tool["claude-code"]) < 999999

    def test_every_config_directory_is_found(self, scan):
        _, summary, by_tool = scan
        labels = {row[2] for row in by_tool["claude-code"]}
        assert {".claude", ".claude-work"} <= labels
        assert summary["by"]["config"]["claude-code:.claude-work"] == CLAUDE_CALL_TOKENS

    def test_stats_cache_fills_pruned_days_and_is_corrected(self, scan):
        _, _, by_tool = scan
        cache_rows = [r for r in by_tool["claude-code"] if r[4] == "cache-corrected"]
        assert len(cache_rows) == 1
        row = cache_rows[0]
        assert row[0] == CACHE_DAY
        # Daily series is input+output (200); all four buckets are 5x that; the measured factor halves it.
        assert row[10] == 500
        assert row[5] + row[6] + row[8] + row[9] == 500

    def test_stats_cache_never_overwrites_a_day_the_transcripts_hold(self, scan):
        _, _, by_tool = scan
        days = {(r[0], r[4]) for r in by_tool["claude-code"]}
        assert (DAY, "cache-corrected") not in days

    def test_no_cache_flag_counts_transcripts_only(self, fake_home):
        rows, summary = census.Scanner(home=str(fake_home), use_stats_cache=False).run()
        assert all(row[4] != "cache-corrected" for row in rows)
        assert "claude_stats_caches" not in summary

    def test_default_factor_applies_to_unmeasured_models(self, fake_home, tmp_path):
        path = fake_home / ".claude/stats-cache.json"
        data = json.loads(path.read_text())
        data["dailyModelTokens"][0]["tokensByModel"] = {"claude-haiku-4-5": 200}
        data["modelUsage"]["claude-haiku-4-5"] = data["modelUsage"]["claude-opus-5"]
        path.write_text(json.dumps(data))
        rows, summary = census.Scanner(home=str(fake_home), default_factor=4.0).run()
        cache_rows = [r for r in rows if r[4] == "cache-corrected"]
        assert cache_rows[0][10] == 250  # 1000 scaled / 4.0 assumed
        # An assumed factor is named, so the repair is never read as measured for that model.
        assert summary["claude_models_with_assumed_factor"] == ["claude-haiku-4-5"]


class TestCodex:
    def test_per_response_records_win_over_running_totals(self, scan):
        _, _, by_tool = scan
        row = next(r for r in by_tool["codex"] if r[3] == "gpt-6")
        assert (row[5], row[8], row[9], row[10], row[11]) == (100, 900, 100, 1100, 1)

    def test_token_count_fallback_skips_repeated_events(self, scan):
        _, _, by_tool = scan
        row = next(r for r in by_tool["codex"] if r[3] == "gpt-5.6")
        assert row[11] == 2
        assert (row[5], row[8], row[9], row[10]) == (400, 100, 50, 550)

    def test_response_count_is_reported(self, scan):
        _, summary, _ = scan
        assert summary["codex_responses"] == 3


class TestOtherTools:
    def test_cline_reads_completed_requests_only(self, scan, editor_root):
        _, _, by_tool = scan
        rows = by_tool["cline"]
        assert len(rows) == 1
        assert rows[0][2].startswith("Code:")
        assert (rows[0][5], rows[0][6], rows[0][8], rows[0][9], rows[0][10], rows[0][11]) == (40, 100, 800, 60, 1000, 1)

    def test_goose_uses_accumulated_totals(self, scan):
        _, _, by_tool = scan
        row = by_tool["goose"][0]
        assert row[3] == "claude-sonnet-5"
        assert row[10] == 600

    def test_aider_counts_message_send_only(self, scan):
        _, _, by_tool = scan
        row = by_tool["aider"][0]
        assert (row[5], row[9], row[10], row[11]) == (300, 40, 340, 1)

    def test_gemini_cli_separates_cached_input(self, scan):
        _, _, by_tool = scan
        row = by_tool["gemini-cli"][0]
        assert (row[5], row[8], row[9], row[10]) == (400, 100, 50, 550)

    def test_opencode_counts_cache_buckets(self, scan):
        _, _, by_tool = scan
        row = by_tool["opencode"][0]
        assert (row[5], row[6], row[8], row[9], row[10]) == (200, 10, 40, 35, 285)

    def test_continue_shortens_the_model_name(self, scan):
        _, _, by_tool = scan
        row = by_tool["continue"][0]
        assert row[3] == "claude-3-7-sonnet-latest"
        assert row[10] == 110


class TestSummary:
    def test_totals_reconcile_with_the_rows(self, scan):
        rows, summary, _ = scan
        assert summary["total_tokens"] == total(rows)
        assert sum(summary["by"]["tool"].values()) == summary["total_tokens"]
        assert sum(summary["by"]["kind"].values()) == summary["total_tokens"]
        assert sum(summary["by"]["month"].values()) == summary["total_tokens"]

    def test_unrecorded_windows_come_from_the_prompt_log(self, scan):
        _, summary, _ = scan
        window = next(w for w in summary["unrecorded_windows"] if w["start"] == GAP_DAY)
        assert window == {"config": ".claude", "start": GAP_DAY, "end": GAP_DAY, "active_days": 1, "prompts": 7}

    def test_absent_sources_are_listed_not_silently_dropped(self, scan):
        _, summary, _ = scan
        assert summary["sources_found"]
        assert any(".aider" in p for p in summary["sources_found"])
        assert "sources_checked_absent" in summary

    def test_listed_paths_do_not_carry_the_home_directory(self, scan, fake_home):
        """The summary is meant to be shareable, so the user's home path never appears in it."""
        _, summary, _ = scan
        listed = summary["sources_found"] + summary["sources_checked_absent"]
        assert listed and all(p.startswith("~" + os.sep) for p in listed)
        assert str(fake_home) not in json.dumps(summary)

    def test_scan_of_an_empty_home_is_valid_and_empty(self, tmp_path):
        rows, summary = census.Scanner(home=str(tmp_path)).run()
        assert rows == []
        assert summary["total_tokens"] == 0
        assert summary["unrecorded_windows"] == []

    def test_a_broken_source_does_not_sink_the_census(self, fake_home):
        (fake_home / ".aider/analytics.jsonl").write_text("{not json at all\n")
        (fake_home / ".local/share/goose/sessions/sessions.db").write_bytes(b"not a database")
        rows, _ = census.Scanner(home=str(fake_home)).run()
        assert total([r for r in rows if r[1] == "claude-code"]) > 0
        assert "aider" not in {r[1] for r in rows}


class TestHelpers:
    def test_local_day_accepts_every_stamp_shape(self):
        assert census.local_day(STAMP) == census.local_day(f"{DAY}T12:00:00+00:00")
        assert census.local_day(1_700_000_000) == census.local_day(1_700_000_000_000)
        assert census.local_day("2026-09-01T12:00:00") == DAY

    def test_read_jsonl_skips_malformed_lines(self, tmp_path):
        path = tmp_path / "x.jsonl"
        path.write_text('{"a": 1}\nnot json\n{"a": 2}\n')
        assert [r["a"] for r in census.read_jsonl(path)] == [1, 2]


def test_cli_writes_both_outputs(fake_home, tmp_path, capsys):
    out = tmp_path / "out"
    assert census.main(["--home", str(fake_home), "--out", str(out)]) == 0
    assert (out / "census.csv").exists() and (out / "census-summary.json").exists()
    summary = json.loads((out / "census-summary.json").read_text())
    body = (out / "census.csv").read_text().splitlines()
    assert body[0] == ",".join(census.COLUMNS)
    assert len(body) - 1 == len(summary["by"]["model"]) or len(body) > 1
    assert "total" in capsys.readouterr().out


class TestLifetimeReconciliation:
    """The stats cache is never auto-cleaned, so its lifetime totals can outlive its dated daily series."""

    def test_no_shortfall_is_reported_as_zero(self, scan):
        _, summary, _ = scan
        assert summary["claude_stats_caches"][".claude"]["undated_lifetime_tokens"] == 0

    def test_a_rolled_over_daily_series_is_measured_not_ignored(self, fake_home):
        path = fake_home / ".claude/stats-cache.json"
        data = json.loads(path.read_text())
        # Lifetime says 10x what the surviving daily rows account for: the series has rolled over.
        for totals in data["modelUsage"].values():
            for key in totals:
                totals[key] *= 10
        path.write_text(json.dumps(data))
        _, summary = census.Scanner(home=str(fake_home)).run()
        cache = summary["claude_stats_caches"][".claude"]
        assert cache["undated_lifetime_tokens"] > 0
        assert "no date" in cache["undated_lifetime_note"]

    def test_undated_usage_is_never_charted_as_a_dated_row(self, fake_home):
        path = fake_home / ".claude/stats-cache.json"
        data = json.loads(path.read_text())
        for totals in data["modelUsage"].values():
            for key in totals:
                totals[key] *= 10
        path.write_text(json.dumps(data))
        rows, summary = census.Scanner(home=str(fake_home)).run()
        # The remainder is reported in the summary only; no row invents a date for it.
        assert summary["total_tokens"] == sum(r[10] for r in rows)
