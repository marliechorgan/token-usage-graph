# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `meter`: what the Claude Code logs cost against a subscription's weekly limit, by the community's published
  formula (dated and sourced in `meter.py`; Anthropic publishes none of it). Splits the estimated use by model,
  project, day, main session or subagent, and token type. With `--readings`, a log of the weekly meter from a
  ten-line status line script, it measures units per meter point with a day-block bootstrap range and compares
  the formula with raw-token and request-count fits. `--self-check` shuffles the readings to show the fit
  collapses. `report --meter` prints the log-only part after the scan.
- `report --prices` prints the cost by month and by model, says how much of it rests on estimated rows, and saves both with
  the price sources in `census-summary.json`. Before, dollars appeared only in the chart image, for the whole period.
- A weekly check that fails when either vendor lists a model the price table does not know (`tools/new_models.py`).
- `docs/make_example.py --keep DIR` keeps the made-up machine's whole report.

### Fixed

- A machine with no logs is told so, instead of being shown a usage error. An output folder that cannot be
  made is one plain line.
- A new model is no longer priced, weighted or charted as an older one whose id it starts with. Opus 5.6 was
  valued at Opus 5 rates, Sonnet 5.6 at Sonnet 5 rates and Fable 5.2 at Fable 5 rates. An id now matches only the same
  model, allowing for a snapshot date, `-latest`, a cloud version suffix or `[1m]`; anything else is reported as
  unpriced until it is added. Variants such as `gpt-5.5-pro`, once valued as the base model, are unpriced too.
- Prices added or checked against the vendors' pages for Fable 5.2, Opus 5.6, Sonnet 5.6, the GPT-6 family, GPT-5.4 mini
  and nano, GPT-5.2-Codex and GPT-5.1. GPT-5.6 Sol is back at its launch price after its promotion.
- Opus 5.5, Sonnet 5.5 and Haiku 5.5 have their own prices. Opus 5.5 and Sonnet 5.5 were being priced as the shorter
  ids they start with, and Haiku 5.5 was unpriced.
- A config dir linked to another's transcripts still has its own stats cache read. A dir linked only after a merge
  keeps the one record of its earlier transcripts there; an overlap with the owner's cache is not counted twice.

- Claude Code's stats cache is compared with the surviving transcripts on each UTC day, the day the cache files a
  line under, and only the part the transcripts no longer account for is repaired. A day with any surviving
  transcript used to skip its cache row entirely, dropping whatever had been pruned from it, and a call near
  midnight UTC could put a day in the chart twice.
- A config directory whose `projects` links to another's, as a second account sharing transcripts does, was read
  twice. That doubled every measured duplication factor, halved the repaired history, and listed the shared
  prompts as unrecorded. It is now read once and named in `claude_duplicate_config_dirs`.
- The duplication factor is measured against the line the count keeps rather than the first line seen, which can
  carry a partial output count, and it is no longer rounded before use.
- `python3 src/token_usage_graph/report.py`, the command the README gives, failed with `ModuleNotFoundError`
  unless the package was installed. `report.py` and `chart.py` now run from a clone, and CI runs `report.py`
  with nothing installed.
- A stats cache in any format with a version of 5 or more was read as holding all four token buckets per line.
  Only the two formats checked against Claude Code are now used (version 4, and version 5 with
  `dailyModelTokensVersion` 5); any other cache is skipped and named in the summary and the scan output.
- Y-axis ticks at quarter values were misprinted: a tick at 1.25B read "1.2B".
- The summary listed the sources it checked by absolute path, which put the user's home directory into a file the
  README calls safe to share. Paths under the home directory are now listed as `~/...`.

### Added

- `claude_models_with_assumed_factor` in the summary, and a line in the scan output, naming the models whose
  cache rows used the default factor because no transcripts were left to measure one.
- `docs/make_example.py`, which regenerates the README example and `docs/example.png` from synthetic logs.
- Tests that write transcripts and a stats cache the way Claude Code 2.1.273 does and check the repair against
  the deduplicated count.

### Changed

- The README example and chart come from synthetic logs.
- The README installs from GitHub; the package is not on PyPI.
- The README says what Pro and Max plans do have (`/usage`, alias `/stats`) and cites
  anthropics/claude-code#91775 and #94224 for the stats cache's inflation. It also warns that a
  `dailyModelTokensVersion` rebuild drops days whose transcripts are gone.

## [2.0.0] — 2026-09-12

Renamed to **Token Usage Graph**. The package is `token_usage_graph`, the command is `token-usage-graph`, and
the repository has moved to `marliechorgan/token-usage-graph`; GitHub redirects the old address. The output
files keep their names, because the scan the tool runs is still a census.

### Changed

- Every piece of prose rewritten so the README works as a runbook an agent can execute without judgment
  calls: it opens with the exact instruction to paste into Claude Code, Codex or Cursor, and `AGENTS.md`
  carries the reporting order and the three double-count traps.
- `report` is the front door everywhere; `scan` and `chart` remain for re-cutting an existing scan.

### Breaking

- `import token_census` is now `import token_usage_graph`; the `token-census` console script is now
  `token-usage-graph`.

## [1.1.0] — 2026-09-12

### Added

- `token-usage-graph report` — scan, per-model table and both charts in one command.
- Per-model reporting: the scan prints a ranked model table (`--all-models` for the full list) and the chart
  takes `--by source|tool|model`.
- `pricing.py` — dated list prices. Each entry carries the date it took effect and a source URL, and a row is
  valued at the price in force on the day it was spent.
- `AGENTS.md`, so Claude Code, Codex and Cursor pick up the repo's conventions automatically.
- Reconciliation of the stats cache's cumulative lifetime totals against its dated daily series; any excess is
  reported as `undated_lifetime_tokens` rather than dropped or invented onto a date.

### Fixed

- OpenAI-family models were priced at one blanket proxy rate, understating Codex by roughly 4x: `gpt-6-astra`
  is a $10/$50 model and was valued at $1.25/$10. Each model now has its own published rate.
- Models with no published rate were being valued anyway, including calls whose model the log never recorded.
  They are now left unpriced and reported with a reason.
- Anthropic models missing from the price table (Opus 4.5/4.1/4, Sonnet 4, Haiku 3.5, Sonnet 3.7) are covered.
- Y-axis ticks could collapse onto duplicate labels: 1.5B, 2.0B and 2.5B all rendered as "2B".
- The price breakdown grew until it overlapped the legend when grouping by model.
- The x-axis printed the year only on the first tick, so a gap in the data read as consecutive months.
- `fold_tail` assumed its caller passed a `defaultdict`.
- Charts no longer emit a matplotlib font warning on every render.

## [1.0.0] — 2026-09-11

First release.

### Added

- `scan` — count local logs from Claude Code (every config directory plus the desktop app's local-agent
  sessions), Codex, Cline, Roo Code, Kilo Code, Goose, Aider, Gemini CLI, OpenCode and Continue.
- `chart` — one monthly chart from any combination of census CSVs, with counted and estimated rows visually
  distinguished, and optional list-price valuation.
- `api` — pull account-side usage from the Anthropic Usage and Cost Admin API and the OpenAI Usage API.
- `import` — estimate chat-product usage from a claude.ai or ChatGPT data export.
- `SKILL.md`, so the repo doubles as a Claude Code skill.
- 55 tests against synthetic fixtures; no test reads a real home directory.

### Measurement decisions

- Transcripts are deduplicated by `(message.id, requestId)`: Claude Code writes one line per content block and
  each carries the same message-level usage, so summing lines roughly doubles the count.
- Claude Code's stats cache is divided by the duplication factor measured per model from the user's own
  transcripts, and those rows are marked `cache-corrected` rather than presented as counts.
- Codex per-response usage is used instead of its per-thread running totals, which spawned sub-agents inherit
  from their parent and which therefore double-count.
- Days with prompts in a prompt log but no surviving token record are reported as unrecorded windows, so a
  floor is never presented as a total.

[2.0.0]: https://github.com/marliechorgan/token-usage-graph/releases/tag/v2.0.0
[1.1.0]: https://github.com/marliechorgan/token-usage-graph/releases/tag/v1.1.0
[1.0.0]: https://github.com/marliechorgan/token-usage-graph/releases/tag/v1.0.0
