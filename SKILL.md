---
name: token-usage-graph
description: Count every token the user's AI coding tools have logged on this machine, break it down per month and per model, price it at the rate in force on the day, and chart it. Reads Claude Code (every config directory, transcripts plus the corrected stats cache), Codex, Cline, Roo Code, Kilo Code, Goose, Aider, Gemini CLI, OpenCode and Continue; optionally the Anthropic and OpenAI usage APIs and a claude.ai or ChatGPT data export. Use when asked "how many tokens have I used", "which models am I using", "chart my token usage", "what did my Claude Code usage look like over time", "how much would that have cost at API prices", or for a token usage graph. Read-only; nothing leaves the machine unless the user asks for the API or export importers.
---

# Token Usage Graph

Measure what the logs actually hold, say plainly what they do not, and draw the graph.

## Run it

One command does everything: the scan, the per-model table and both charts. From the skill directory, with
nothing installed:

```bash
python3 src/token_usage_graph/report.py --out ./token-usage-graph --prices
```

Installed as a package, that is `token-usage-graph report`. The pieces are also available separately as
`scan`, `chart`, `api`, `import` and `meter` (estimated weekly-limit use; see the README). To re-chart an existing scan a different way:

```bash
python3 src/token_usage_graph/chart.py out/by-model.png out/census.csv --by model --prices
```

`--by` takes `source` (per config directory, the default), `tool`, or `model`.

Only when the user asks and supplies what is needed:

```bash
python3 src/token_usage_graph/usage_api.py --since 2026-01-01 --out ./token-usage-graph   # admin key in env
python3 src/token_usage_graph/exports.py ~/Downloads/conversations.json --out ./token-usage-graph
```

Chart several CSVs together by listing them all after the PNG path.

## The basis

Report on one count per API call. Three traps produce a number that looks right and is roughly double:

- Claude Code writes one transcript line per content block, each carrying the whole call's usage. The
  scanner deduplicates by `(message.id, requestId)`.
- Claude Code's stats cache and its `/usage` Stats tab sum those lines, so they inflate too. For each UTC day
  and model, the scanner repairs only what the surviving transcripts do not account for, divides it by the
  duplication factor measured per model from this machine's own transcripts, and marks the rows
  `cache-corrected`.
- Codex's per-thread running totals are inherited by spawned sub-agents, so summing threads double-counts. The
  scanner uses per-response usage.

Never present the line-sum figure and the deduplicated figure as the same thing. If the user has seen a bigger
number before, that is usually why. Say so.

## Report in this order

1. The counted total.
2. The per-model split from `by.model` in the summary, printed by the scan. This is usually the cut the user
   wants: which models the tokens went to, and what share the largest one holds.
3. The cache-corrected portion and the factor it was divided by, naming any model in
   `claude_models_with_assumed_factor` (divided by the default, not a measured factor).
4. The unrecorded windows, with their prompt counts, so the size of what is missing is visible.
5. `undated_lifetime_tokens`, if non-zero: usage the stats cache knows happened but cannot date.
6. What has no local record at all: chat products, API usage, cloud sessions, other machines, and editors that
   keep no token log.

`census-summary.json` holds counts only, so it is the file to hand over if the user wants to share or compare.

## What the user is likely to have

`cleanupPeriodDays` defaults to 30, so expect about a month of high-resolution transcripts and a longer, coarser
tail from the stats cache, which is kept until manually deleted. On Pro and Max the official view is `/usage`
(alias `/stats`): plan usage bars, activity stats and a usage breakdown. Those plans have no organisation
analytics dashboard. The Stats tab counts every transcript line, so its token totals read roughly twice this
tool's; say so if the user compares them.

## With `--prices`

Each row is valued at the list price in force on the day it was spent, from `pricing.py`, which carries an
effective date and a source URL per entry. Say three things: this is list-price value, not what a subscription
charges; models with no published rate are left unpriced and listed with a reason; and the table should be
re-checked against the vendors' current published prices before anyone quotes a figure.
