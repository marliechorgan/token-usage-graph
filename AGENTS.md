# AGENTS.md

Instructions for an AI agent working with this repository, in the [agents.md](https://agents.md) convention.
Claude Code, Codex, Cursor and others read this file automatically.

Two jobs happen here. Read the one you are doing.

---

## Job 1: someone asked how many tokens they have used

One command answers it. From this clone, with nothing installed:

```bash
python3 src/token_usage_graph/report.py --out ./token-usage-graph --prices
```

Or, if the package is installed:

```bash
token-usage-graph report --out ./token-usage-graph --prices
```

That writes `census.csv`, `census-summary.json`, `by-source.png` and `by-model.png`, and prints the totals,
the per-model table and the gaps. The scanner is standard-library Python and reads only local log files. If
matplotlib is missing the charts are skipped and everything else still runs; say so rather than installing
anything without being asked.

### Read `census-summary.json`, not just the console

It holds `by.tool`, `by.config`, `by.model`, `by.month` and `by.kind`; coverage spans per source; the measured
duplication factors; the unrecorded windows; `undated_lifetime_tokens`; and the list of sources checked and not
found. It contains counts only, no prompt text or file contents, so you can quote it in full.

### Report in this order

1. **The counted total**, on the basis of one count per API call.
2. **Per model.** `by.model` is usually what the person actually wants: which models the tokens went to, and
   what share the largest one carries.
3. **The cache-corrected portion** and the factor it was divided by. Say it is an estimate. Name every model in
   `claude_models_with_assumed_factor`: its history was divided by the default factor, not a measured one. If a
   cache in `claude_stats_caches` carries `skipped`, say that its days are missing and why.
4. **The unrecorded windows**, with prompt counts, so the size of what is missing is visible.
5. **Undated usage**, if `undated_lifetime_tokens` is non-zero: the stats cache knows it happened but cannot
   place it on a day.
6. **What has no local record at all**: chat products, API usage, cloud sessions, other machines.

If `claude_duplicate_config_dirs` is not empty, say which config directory shares another's transcripts; it was
read once.

If `--prices` was used, say three things. The figure is list-price value, not what a subscription charges.
Models with no published rate were left unpriced and are listed with a reason. The price table should be
checked against the vendors' current published prices before anyone quotes a number. The run prints its
sources.

### Three traps that produce a number roughly double the truth

Never present any of these as a count. If the person has seen a much bigger number before, this is usually why.

- **Claude Code writes one transcript line per content block**, and each line carries the whole call's `usage`.
  Summing lines double-counts. The scanner deduplicates by `(message.id, requestId)`.
- **Claude Code's stats cache and its `/usage` Stats tab sum those same lines**, so they inflate too
  ([anthropics/claude-code#91775](https://github.com/anthropics/claude-code/issues/91775)). For each UTC day
  and model, the scanner repairs only what the surviving transcripts do not account for, divides it by the
  duplication factor measured per model from that machine's own transcripts, and marks the rows
  `cache-corrected`.
- **Codex's per-thread running totals are inherited by spawned sub-agents.** Summing threads double-counts every
  sub-agent. The scanner uses per-response usage.

### What the person probably has

`cleanupPeriodDays` defaults to 30, so most people have about a month of transcripts. `stats-cache.json` is
kept until manually deleted, so the lifetime per-model totals usually reach back to first use. Expect a
detailed recent month and a coarser tail. On Pro and Max the official view is `/usage` (alias `/stats`), which
shows plan usage bars, activity stats and a usage breakdown; there is no organisation analytics dashboard on
those plans. Its token totals count every transcript line, so they will read roughly twice this tool's figure.
Do not present that difference as usage the scan missed.

---

## Job 2: changing this repository

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest        # must stay green
.venv/bin/python -m ruff check .  # must stay clean
```

### Layout

| Path | Role |
| --- | --- |
| `src/token_usage_graph/census.py` | every local-log scanner; standard library only |
| `src/token_usage_graph/pricing.py` | dated list prices, one entry per model per effective date, each with a source |
| `src/token_usage_graph/chart.py` | rendering; the only module allowed a third-party dependency (matplotlib) |
| `src/token_usage_graph/report.py` | scan plus both charts in one command |
| `src/token_usage_graph/meter.py` | estimated weekly-limit use per call by the community formula (dated, sourced), and calibration against the user's own meter readings; standard library only |
| `src/token_usage_graph/usage_api.py` | Anthropic and OpenAI admin usage APIs |
| `src/token_usage_graph/exports.py` | claude.ai and ChatGPT data exports |
| `tests/conftest.py` | a synthetic home directory with exactly-known logs |
| `docs/make_example.py` | regenerates the README example output and `docs/example.png` from synthetic logs; `--meter` prints the meter example |

### Rules

- **One count per API call.** Deduplicate repeated lines. Never sum running totals. Both mistakes inflate by
  about 2x and both look entirely plausible in the output.
- **An estimate is labelled.** Anything that is not a direct count gets a `kind` outside
  `chart.COUNTED_KINDS`, so the chart tints it. Existing kinds: `cache-corrected`, `export-estimate`.
- **Absence is reported, not assumed.** Call `self.note(exists, path)` for every source so it lands in
  `sources_found` or `sources_checked_absent`. "We did not look" must never read as "there was nothing".
- **Never price a model you cannot source.** `pricing.price_for` returns `None` for an unknown model and the
  caller reports it. Borrowing a neighbouring model's rate turns a missing measurement into a wrong number that
  looks like an answer. The blanket proxy this replaced was understating Codex by about 4x.
- **Prices are dated.** Every entry carries the day it took effect and a source URL. Anthropic has been stable
  per model since launch; OpenAI cut GPT-5.6 prices twice in 2026, so the day of use decides the rate.
- **Counts only.** No prompt text, no file contents, no absolute paths beyond config-directory names, ever.
- **No real usage in the repository.** The README example and `docs/example.png` come from
  `docs/make_example.py`. Never paste output from a real machine into a tracked file.
- **Standard library only** outside `chart.py`. The scanner must run on a stranger's machine with no install.
- **Never read a real home directory in a test.** Everything runs against `Scanner(home=tmp_path)`.

### Adding a tool

One scanner method and one test. Read the target tool's own source for its field names rather than guessing.
A guessed field silently reads zero, which looks exactly like a working scan. Full steps are in
[CONTRIBUTING.md](CONTRIBUTING.md).

### Before you say it works

Run the tests, run ruff, then run `report` against the real machine and look at the PNG. Two bugs in this
repo's history were invisible to the test suite and obvious on sight: y-axis ticks collapsing onto duplicate
labels, and a price breakdown growing until it overlapped the legend. Rendering is a verification step.
