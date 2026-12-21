"""Cost by month and by model, checked against sums done by hand."""

from __future__ import annotations

import csv
import json

import pytest

from token_usage_graph import report
from token_usage_graph.costs import cost_summary

FIELDS = ["day", "tool", "config", "model", "kind", "input", "cache_write", "cache_write_1h", "cache_read", "output", "total"]


def write(path, rows):
    with open(path, "w", newline="") as handle:
        out = csv.DictWriter(handle, FIELDS)
        out.writeheader()
        for day, model, kind, tokens in rows:
            out.writerow(dict.fromkeys(FIELDS, 0) | {"day": day, "tool": "claude-code", "config": ".claude", "model": model,
                                                     "kind": kind, "input": tokens, "total": tokens})
    return path


def test_months_models_estimates_and_unpriced_tokens_are_kept_apart(tmp_path):
    costs = cost_summary([write(tmp_path / "c.csv", [
        ("2026-11-30", "claude-opus-5-5", "transcript", 1_000_000),        # $4
        ("2026-12-01", "claude-opus-5-6-20261221", "transcript", 2_000_000),   # $8
        ("2026-12-02", "claude-opus-4-1", "cache-corrected", 1_000_000),   # $15, an estimate
        ("2026-12-03", "claude-opus-9", "transcript", 5_000_000)])])       # no published price
    assert costs["by_month"] == {"2026-11": 4.0, "2026-12": 23.0}
    assert costs["by_model"] == {"claude-opus-4-1": 15.0, "claude-opus-5-6": 8.0, "claude-opus-5-5": 4.0}
    assert (costs["total"], costs["of_which_estimated"]) == (27.0, 15.0)
    assert costs["tokens_with_no_published_price"] == {"claude-opus-9": 5_000_000}


def test_the_report_puts_the_monthly_cost_in_the_summary_the_readme_sends_an_agent_to(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"

    def scan(args):
        out.mkdir(exist_ok=True)
        write(out / "census.csv", [("2026-12-01", "claude-opus-5-6", "transcript", 1_000_000)])
        (out / "census-summary.json").write_text(json.dumps({"total_tokens": 1_000_000}))

    monkeypatch.setattr(report.census, "main", scan)
    report.main(["--out", str(out), "--prices", "--no-chart"])
    summary = json.loads((out / "census-summary.json").read_text())
    assert summary["total_tokens"] == 1_000_000
    assert summary["list_price_usd"]["by_month"] == {"2026-12": pytest.approx(4.0)}
    assert summary["list_price_usd"]["price_sources"]
    assert "2026-12 $4" in capsys.readouterr().out
