"""Command-line entry point: ``token-usage-graph <command>`` / ``python3 -m token_usage_graph <command>``."""

from __future__ import annotations

import sys

from token_usage_graph import __version__

COMMANDS = {
    "report": ("scan and chart in one go — start here", "token_usage_graph.report"),
    "scan": ("count the tokens in this machine's local logs", "token_usage_graph.census"),
    "meter": ("estimate weekly-limit use from the logs; calibrate against meter readings", "token_usage_graph.meter"),
    "chart": ("render a monthly chart from census CSVs", "token_usage_graph.chart"),
    "api": ("pull usage from the Anthropic / OpenAI admin APIs", "token_usage_graph.usage_api"),
    "import": ("estimate tokens from a claude.ai or ChatGPT data export", "token_usage_graph.exports"),
}


def usage(stream=sys.stdout) -> None:
    print(f"token-usage-graph {__version__}\n\nusage: token-usage-graph <command> [options]\n", file=stream)
    for name, (help_text, _) in COMMANDS.items():
        print(f"  {name:<7} {help_text}", file=stream)
    print("\nRun a command with --help for its options.", file=stream)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        usage()
        return 0
    if argv[0] in ("-V", "--version"):
        print(__version__)
        return 0
    command = argv.pop(0)
    if command not in COMMANDS:
        print(f"token-usage-graph: unknown command {command!r}\n", file=sys.stderr)
        usage(sys.stderr)
        return 2
    from importlib import import_module

    return import_module(COMMANDS[command][1]).main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
