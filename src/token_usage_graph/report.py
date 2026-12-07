#!/usr/bin/env python3
"""Scan this machine and render the charts in one command.

``token-usage-graph report`` is the front door: it scans the local logs, writes the CSV and summary, renders a chart
by source and a chart by model, and prints what it found and what it could not see. Everything it does is
available separately as ``scan`` and ``chart``; this is the version you run when you just want the answer.
"""

from __future__ import annotations

import argparse
import os
import sys

if not __package__:  # run as a file from a clone: make the package importable without installing it
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from token_usage_graph import census

__all__ = ["main"]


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
    if args.meter:
        from token_usage_graph import meter

        print()
        meter.main(["--home", args.home] if args.home else [])

    if args.no_chart:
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
