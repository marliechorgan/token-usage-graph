"""The chart: series naming, grouping, tail folding, axis labels, and that a PNG comes out.

Pricing moved to pricing.py and is covered by test_pricing.py.
"""

from __future__ import annotations

import csv

import pytest

pytest.importorskip("matplotlib", reason="chart rendering is an optional extra")

from token_usage_graph import chart

COLUMNS = ["day", "tool", "config", "model", "kind",
           "input", "cache_write", "cache_write_1h", "cache_read", "output", "total", "calls"]


def write_csv(path, rows):
    with open(path, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    return str(path)


def row(day, tool, config, model, kind, inp=0, cw=0, cw1h=0, cr=0, out=0, calls=1):
    return [day, tool, config, model, kind, inp, cw, cw1h, cr, out, inp + cw + cr + out, calls]


class TestLoading:
    def test_series_names_are_readable(self):
        assert chart.series_name({"tool": "claude-code", "config": ".claude"}) == "Claude Code · .claude"
        assert chart.series_name({"tool": "cline", "config": "Code:saoudrizwan.claude-dev"}) == "Cline · Code"
        assert chart.series_name({"tool": "codex", "config": ".codex"}) == "Codex"

    def test_counted_and_estimated_rows_stay_separate(self, tmp_path):
        path = write_csv(tmp_path / "c.csv", [
            row("2026-09-01", "claude-code", ".claude", "claude-opus-5", "transcript", inp=1000),
            row("2026-09-01", "claude-code", ".claude", "claude-opus-5", "cache-corrected", inp=500),
            row("2026-09-01", "claude-ai-chat", "export", "claude.ai", "export-estimate", inp=250),
        ])
        months, totals, _, _ = chart.load([path])
        assert months["2026-09"][("Claude Code · .claude", True)] == 1000
        assert months["2026-09"][("Claude Code · .claude", False)] == 500
        assert months["2026-09"][("claude.ai chat (est.)", False)] == 250
        assert totals["Claude Code · .claude"] == 1500

    def test_several_csvs_merge(self, tmp_path):
        a = write_csv(tmp_path / "a.csv", [row("2026-09-01", "codex", ".codex", "gpt-6", "transcript", inp=10)])
        b = write_csv(tmp_path / "b.csv", [row("2026-09-02", "codex", ".codex", "gpt-6", "transcript", inp=20)])
        _, totals, _, _ = chart.load([a, b])
        assert totals["Codex"] == 30

    def test_unpriced_tokens_are_reported(self, tmp_path):
        path = write_csv(tmp_path / "c.csv",
                         [row("2026-09-01", "claude-code", ".claude", "mystery-model", "transcript", inp=99)])
        *_, unpriced = chart.load([path])
        assert unpriced == 99


def test_tail_folds_into_other_so_hues_never_run_out():
    months = {"2026-09": {(f"tool {i}", True): 100 - i for i in range(12)}}
    totals = {f"tool {i}": 100 - i for i in range(12)}
    value = {f"tool {i}": 1.0 for i in range(12)}
    order = chart.fold_tail(months, totals, value, keep=7)
    assert len(order) == 8 and order[-1] == "Other"
    assert len(order) <= len(chart.HUES)
    assert sum(months["2026-09"].values()) == sum(100 - i for i in range(12))
    assert totals["Other"] == sum(100 - i for i in range(7, 12))


def test_render_writes_a_png(tmp_path):
    path = write_csv(tmp_path / "census.csv", [
        row("2026-08-01", "claude-code", ".claude", "claude-opus-5", "cache-corrected", inp=5_000_000),
        row("2026-09-01", "claude-code", ".claude", "claude-opus-5", "transcript", inp=10_000_000, out=1_000_000),
        row("2026-09-01", "codex", ".codex", "gpt-6", "transcript", inp=2_000_000),
    ])
    out = tmp_path / "chart.png"
    assert chart.main([str(out), path, "--prices"]) == 0
    assert out.exists() and out.stat().st_size > 10_000
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_handles_a_single_month(tmp_path):
    path = write_csv(tmp_path / "census.csv",
                     [row("2026-09-01", "aider", ".aider", "claude-opus-5", "transcript", inp=1000)])
    out = tmp_path / "one.png"
    assert chart.main([str(out), path]) == 0
    assert out.exists()


def test_empty_input_is_an_error_not_a_blank_chart(tmp_path, capsys):
    path = write_csv(tmp_path / "empty.csv", [])
    with pytest.raises(SystemExit):
        chart.main([str(tmp_path / "x.png"), path])


def test_axis_labels_never_collapse_two_ticks_onto_one_string():
    """Matplotlib picks tick positions, not the formatter — half-billion ticks must stay distinguishable."""
    ticks = [0, 5e8, 1e9, 1.5e9, 2e9, 2.5e9, 3e9]
    labels = [chart.axis_label(t) for t in ticks]
    assert len(set(labels)) == len(labels)
    assert labels[:4] == ["0", "500M", "1B", "1.5B"]


def test_axis_labels_print_the_tick_itself_not_a_rounded_neighbour():
    """Near a 2B peak matplotlib steps in quarters; a tick at 1.25B labelled "1.2B" misplaces the gridline."""
    ticks = [2.5e8, 1.25e9, 1.75e9, 1.25e6, 1.7500000000000002e9]
    assert [chart.axis_label(t) for t in ticks] == ["250M", "1.25B", "1.75B", "1.25M", "1.75B"]


class TestGrouping:
    """--by changes what a stacked series means."""

    def test_by_source_separates_config_directories(self, tmp_path):
        path = write_csv(tmp_path / "c.csv", [
            row("2026-09-01", "claude-code", ".claude", "claude-opus-5", "transcript", inp=10),
            row("2026-09-01", "claude-code", ".claude-work", "claude-opus-5", "transcript", inp=20),
        ])
        _, totals, _, _ = chart.load([path], "source")
        assert set(totals) == {"Claude Code · .claude", "Claude Code · .claude-work"}

    def test_by_tool_merges_them(self, tmp_path):
        path = write_csv(tmp_path / "c.csv", [
            row("2026-09-01", "claude-code", ".claude", "claude-opus-5", "transcript", inp=10),
            row("2026-09-01", "claude-code", ".claude-work", "claude-opus-5", "transcript", inp=20),
        ])
        _, totals, _, _ = chart.load([path], "tool")
        assert totals == {"Claude Code": 30}

    def test_by_model_splits_on_the_model_and_collapses_dated_ids(self, tmp_path):
        path = write_csv(tmp_path / "c.csv", [
            row("2026-09-01", "claude-code", ".claude", "claude-opus-5", "transcript", inp=10),
            row("2026-09-01", "claude-code", ".claude-work", "claude-haiku-4-5-20251001", "transcript", inp=20),
            row("2026-09-01", "codex", ".codex", "gpt-6-astra", "transcript", inp=5),
        ])
        _, totals, _, _ = chart.load([path], "model")
        assert totals == {"claude-opus-5": 10, "claude-haiku-4-5": 20, "gpt-6-astra": 5}

    def test_a_new_model_is_not_drawn_as_the_one_its_id_starts_with(self):
        names = [chart.model_name({"model": m}) for m in ("claude-opus-5", "claude-opus-5-6", "claude-opus-5-7")]
        assert names == ["claude-opus-5", "claude-opus-5-6", "claude-opus-5-7"]

    def test_every_grouper_is_reachable_from_the_cli(self, tmp_path):
        path = write_csv(tmp_path / "c.csv",
                         [row("2026-09-01", "codex", ".codex", "gpt-6-astra", "transcript", inp=1_000_000)])
        for group_by in chart.GROUPERS:
            out = tmp_path / f"{group_by}.png"
            assert chart.main([str(out), path, "--by", group_by]) == 0
            assert out.exists()
