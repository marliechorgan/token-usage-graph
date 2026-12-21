#!/usr/bin/env python3
"""Scan this machine and render the charts in one command.

``token-usage-graph report`` is the front door: it scans the local logs, writes the CSV and summary, renders a chart
by source and a chart by model, and prints what it found and what it could not see. Everything it does is
available separately as ``scan`` and ``chart``; this is the version you run when you just want the answer.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys

if not __package__:  # run as a file from a clone: make the package importable without installing it
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from token_usage_graph import census

__all__ = ["main"]


def has_rows(path) -> bool:
    with open(path, newline="", encoding="utf-8") as handle:
        return next(csv.DictReader(handle), None) is not None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="./token-usage-graph", help="directory for the CSV, summary and charts")
    parser.add_argument("--home", default=None, help="scan this directory as the home directory (default: ~)")
    parser.add_argument("--prices", action="store_true", help="also value the tokens at published list prices")
    parser.add_argument("--no-chart", action="store_true", help="skip the charts (no matplotlib needed)")
    parser.add_argument("--all-models", action="store_true", help="print every model, not just the ten largest")
    parser.add_argument("--meter", action="store_true",
                        help="also estimate what the Claude Code logs cost against the weekly limit (see meter --help)")
    args = parser.parse_args(argv)
    try:
        os.makedirs(args.out, exist_ok=True)
    except OSError as error:
        parser.error(f"cannot write to {args.out}: {error.strerror}")

    scan_args = ["--out", args.out]
    if args.home:
        scan_args += ["--home", args.home]
    if args.all_models:
        scan_args.append("--all-models")
    census.main(scan_args)

    csv_path = os.path.join(args.out, "census.csv")
    extra = [os.path.join(args.out, name) for name in
             ("census-api.csv", "census-export-claude-ai-chat.csv", "census-export-chatgpt-chat.csv")
             if os.path.exists(os.path.join(args.out, name))]
    if extra:
        print(f"including {len(extra)} imported file(s) alongside the local scan")
    if args.prices and any(has_rows(path) for path in (csv_path, *extra)):
        from token_usage_graph.costs import cost_summary, print_costs

        costs = cost_summary([csv_path, *extra])
        print_costs(costs)
        summary_path = os.path.join(args.out, "census-summary.json")
        with open(summary_path, encoding="utf-8") as handle:
            summary = json.load(handle)
        summary["list_price_usd"] = costs
        with open(summary_path, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=1)
    if args.meter:
        from token_usage_graph import meter

        print()
        meter.main(["--home", args.home] if args.home else [])

    if args.no_chart:
        return 0
    if not any(has_rows(path) for path in (csv_path, *extra)):
        print("\nNo usage records found, so there is nothing to chart. That is normal if none of the tools\n"
              "listed in the README has run on this machine. If one has, point at its home folder with --home.")
        return 0
    try:
        from token_usage_graph import chart
    except ImportError:
        print("\nCharts need matplotlib: pip install matplotlib  (the scan above is already written)")
        return 0

    for group_by, filename in (("source", "by-source.png"), ("model", "by-model.png")):
        out_png = os.path.join(args.out, filename)
        chart_args = [out_png, csv_path, *extra, "--by", group_by]
        if args.prices:
            chart_args.append("--prices")
        chart.main(chart_args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
