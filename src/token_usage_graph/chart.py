#!/usr/bin/env python3
"""Render one chart from census CSVs: tokens per month, stacked by source. Requires matplotlib.

Solid bars are counted (transcripts, API reports). Tinted bars are estimated: Claude Code's stats cache corrected
for line duplication, or a chat export sized from text length. ``--prices`` adds what the same tokens would cost
at list prices, using the table in this module — check it against the vendors' current price lists before quoting.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import textwrap
from collections import defaultdict
from datetime import date, datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter

if not __package__:  # run as a file from a clone: make the package importable without installing it
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from token_usage_graph import pricing

__all__ = ["load", "main", "render"]

BILLION = 1e9

#: Categorical hues in a fixed order, validated for colour-vision deficiency at adjacent pairs.
HUES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
SURFACE, INK, INK_SOFT, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"

#: Row kinds that are a real count rather than an estimate.
COUNTED_KINDS = {"transcript", "api-report"}

TOOL_LABELS = {
    "claude-code": "Claude Code", "codex": "Codex", "cline": "Cline", "roo-code": "Roo Code",
    "kilo-code": "Kilo Code", "goose": "Goose", "aider": "Aider", "gemini-cli": "Gemini CLI",
    "opencode": "OpenCode", "continue": "Continue", "anthropic-api": "Anthropic API",
    "openai-api": "OpenAI API", "claude-ai-chat": "claude.ai chat (est.)", "chatgpt-chat": "ChatGPT (est.)",
}

#: Prices are dated, per model, and live in pricing.py. A model with no published rate stays unpriced rather
#: than borrowing a neighbour's: see pricing.unpriced_models().
PRICE_FAMILIES = tuple(pricing.PRICES)


def series_name(row) -> str:
    """One series per store: the tool, plus which config directory or editor it came from."""
    label = TOOL_LABELS.get(row["tool"], row["tool"])
    if row["tool"] == "claude-code":
        return f"{label} · {row['config']}"
    if row["tool"] in ("cline", "roo-code", "kilo-code"):
        return f"{label} · {row['config'].split(':')[0]}"
    return label


def tool_name(row) -> str:
    """One series per tool, merging every config directory of the same tool."""
    return TOOL_LABELS.get(row["tool"], row["tool"])


def model_name(row) -> str:
    """One series per model. Dated ids collapse onto their family so a release does not split the series."""
    model = row["model"] or "unknown"
    for family in PRICE_FAMILIES:
        if model.startswith(family):
            return family
    return model


#: What `--by` groups the stacked bars by.
GROUPERS = {"source": series_name, "tool": tool_name, "model": model_name}


def load(paths, group_by="source"):
    """Read census CSVs into (months -> (series, counted) -> tokens), series totals, value, unpriced tokens."""
    grouper = GROUPERS[group_by]
    months = defaultdict(lambda: defaultdict(float))
    totals, value = defaultdict(float), defaultdict(float)
    unpriced = 0
    for path in paths:
        with open(path) as fh:
            for row in csv.DictReader(fh):
                name = grouper(row)
                counted = row["kind"] in COUNTED_KINDS
                tokens = int(row["total"])
                months[row["day"][:7]][(name, counted)] += tokens
                totals[name] += tokens
                usd = pricing.price_row(row["model"], date.fromisoformat(row["day"]), int(row["input"]),
                                        int(row["cache_write"]), int(row["cache_write_1h"]),
                                        int(row["cache_read"]), int(row["output"]))
                value[name] += usd
                if usd == 0 and tokens:
                    unpriced += tokens
    return months, totals, value, unpriced


def fold_tail(months, totals, value, keep=7):
    """Collapse the smallest series into "Other" so the palette never needs a ninth hue."""
    order = sorted(totals, key=lambda s: -totals[s])
    if len(order) <= keep + 1:
        return order
    tail = set(order[keep:])
    for month in months:
        for (name, counted), tokens in list(months[month].items()):
            if name in tail:
                key = ("Other", counted)
                months[month][key] = months[month].get(key, 0) + tokens
                del months[month][(name, counted)]
    for name in tail:
        totals["Other"] = totals.get("Other", 0) + totals.pop(name)
        value["Other"] = value.get("Other", 0) + value.pop(name, 0)
    return [*order[:keep], "Other"]


def format_tokens(value) -> str:
    return f"{value / BILLION:.1f}B" if value >= 0.05 * BILLION else f"{value / 1e6:.0f}M"


def axis_label(value, _position=None) -> str:
    """Tick label that prints the tick's own value.

    Matplotlib chooses tick positions independently of the formatter, so a whole-number format turns ticks at
    1.5B, 2.0B and 2.5B into three identical "2B" labels, and a one-decimal format prints a tick at 1.25B as
    "1.2B". Up to six significant figures, trailing zeros dropped, prints every tick as itself.
    """
    if value == 0:
        return "0"
    if value >= BILLION:
        return f"{value / BILLION:g}B"
    return f"{value / 1e6:g}M"


def render(months, totals, value, unpriced, out_path, title="Tokens per month", show_prices=False):
    order = fold_tail(months, totals, value)
    labels = sorted(months)
    colour = {name: HUES[i] for i, name in enumerate(order)}
    total = sum(totals.values())
    counted = sum(v for m in labels for (_, is_counted), v in months[m].items() if is_counted)

    plt.rcParams.update({
        "font.family": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"], "axes.edgecolor": AXIS,
        "xtick.color": MUTED, "ytick.color": MUTED, "axes.titlecolor": INK, "text.color": INK,
        "text.parse_math": False,
    })
    fig, ax = plt.subplots(figsize=(12.5, 7.2), dpi=200)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color=GRID, lw=0.8)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(length=0, labelsize=10)

    xs = list(range(len(labels)))
    bottom = [0.0] * len(labels)
    for name in order:
        for is_counted, alpha in ((True, 1.0), (False, 0.4)):
            values = [months[m].get((name, is_counted), 0) for m in labels]
            if not any(values):
                continue
            ax.bar(xs, values, bottom=bottom, width=0.6, color=colour[name], alpha=alpha,
                   edgecolor=SURFACE, linewidth=1.6, zorder=2)
            bottom = [b + v for b, v in zip(bottom, values)]
    for x, top in zip(xs, bottom):
        ax.annotate(format_tokens(top), (x, top), xytext=(0, 5), textcoords="offset points",
                    ha="center", fontsize=9.5, fontweight="bold", color=INK)

    ax.set_xticks(xs)
    # Show the year on the first tick and whenever it changes, so a gap in the data never reads as consecutive months.
    tick_labels = []
    for i, month in enumerate(labels):
        new_year = i == 0 or month[:4] != labels[i - 1][:4]
        tick_labels.append(datetime.strptime(month, "%Y-%m").strftime("%b %Y" if new_year else "%b"))
    ax.set_xticklabels(tick_labels)
    ax.set_ylim(0, max(bottom) * 1.18 if max(bottom, default=0) else 1)
    ax.yaxis.set_major_formatter(FuncFormatter(axis_label))
    ax.set_title(title, loc="left", fontsize=12.5, fontweight="bold", pad=12)
    handles = [Patch(facecolor=colour[n], label=n) for n in order]
    handles.append(Patch(facecolor=colour[order[0]], alpha=0.4, label="tinted = estimated"))
    ax.legend(handles=handles, loc="lower right", bbox_to_anchor=(1, 1.0), ncol=min(len(handles), 4),
              frameon=False, fontsize=8.8, handlelength=1.1, handleheight=1.1, borderaxespad=0, columnspacing=1.4)

    span = (f"{datetime.strptime(labels[0], '%Y-%m'):%b %Y} – {datetime.strptime(labels[-1], '%Y-%m'):%b %Y}")
    hero = (f"≈{total / BILLION:.0f} billion tokens" if total >= BILLION else f"≈{total / 1e6:.0f} million tokens")
    subtitle = (
        f"Every source with a token record, {span}. {format_tokens(counted)} counted, one count per API call; "
        f"{format_tokens(total - counted)} estimated (stats caches corrected for line duplication, chat exports "
        "sized from text length).\nNot counted: products with no token record, cloud sessions, other machines, "
        "and anything the tools have already pruned."
    )
    if show_prices:
        # Cap the breakdown: grouping by model can produce eight series, and an unbounded list runs into the legend.
        priced = sorted(((n, v) for n, v in value.items() if v), key=lambda nv: -nv[1])
        breakdown = " · ".join(f"{n} ${v:,.0f}" for n, v in priced[:4])
        if len(priced) > 4:
            breakdown += f" · and {len(priced) - 4} more"
        subtitle += (f"\nAt the list price in force on each day, these tokens would have cost about "
                     f"${sum(value.values()):,.0f} — {breakdown}"
                     + (f". {format_tokens(unpriced)} tokens are on models with no published rate and are "
                        "left unpriced." if unpriced else "."))
    subtitle = "\n".join(textwrap.fill(par, 150) for par in subtitle.split("\n"))
    extra_lines = max(0, subtitle.count("\n") - 2)
    fig.subplots_adjust(top=0.74 - 0.022 * extra_lines, bottom=0.13, left=0.065, right=0.975)
    fig.text(0.065, 0.945, hero, fontsize=28, fontweight="bold", color=INK, va="center")
    fig.text(0.065, 0.86 - 0.012 * extra_lines, subtitle, fontsize=9.6, color=INK_SOFT, va="center", linespacing=1.5)
    footer = ("Token Usage Graph · transcripts deduplicated by message id and request id; Claude Code's own stats "
              "cache sums every streamed line and is divided by the factor measured on this machine, or an "
              "assumed one for models with no transcripts left; Codex per-response usage, since its per-thread "
              "totals double count sub-agents.")
    fig.text(0.065, 0.04, textwrap.fill(footer, 175), fontsize=7.4, color=MUTED, va="center", linespacing=1.5)
    fig.savefig(out_path, facecolor=SURFACE)
    plt.close(fig)
    return total, len(order)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", help="PNG to write")
    parser.add_argument("csv", nargs="+", help="census.csv, and any census-api.csv / census-export-*.csv")
    parser.add_argument("--prices", action="store_true", help="add the list-price value of the same tokens")
    parser.add_argument("--by", choices=sorted(GROUPERS), default="source",
                        help="stack the bars by store (default), by tool, or by model")
    parser.add_argument("--title", default=None, help="chart title (defaults to match --by)")
    args = parser.parse_args(argv)

    months, totals, value, unpriced = load(args.csv, args.by)
    if not months:
        parser.error("no rows to chart")
    title = args.title or {"source": "Tokens per month", "tool": "Tokens per month, by tool",
                           "model": "Tokens per month, by model"}[args.by]
    total, series = render(months, totals, value, unpriced, args.out, title, args.prices)
    print(f"wrote {args.out}  ({format_tokens(total)} tokens across {series} {args.by}s)")
    if args.prices:
        missing = pricing.unpriced_models()
        if missing:
            print(f"  {format_tokens(sum(missing.values()))} left unpriced — no published per-token rate:")
            for model, tokens in list(missing.items())[:5]:
                reason = pricing.KNOWN_UNPRICED.get(model, "no published rate found")
                print(f"    {model:<26} {format_tokens(tokens):>8}  ({reason})")
        print(f"  prices: {pricing.ANTHROPIC_SOURCE}")
        print(f"          {pricing.OPENAI_SOURCE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
