# Token Usage Graph

Every AI coding tool on your machine writes down what it spent. This reads all of it, counts each call once,
prices it at the rate that applied on the day, and draws the graph.

[![CI](https://github.com/marliechorgan/token-usage-graph/actions/workflows/ci.yml/badge.svg)](https://github.com/marliechorgan/token-usage-graph/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

## Point your agent at it

Paste this into Claude Code, Codex, Cursor, or whatever you use:

```text
Clone https://github.com/marliechorgan/token-usage-graph and run
python3 src/token_usage_graph/report.py --out ./token-usage-graph --prices
Then read token-usage-graph/census-summary.json and tell me how many tokens
I have used in total, per month and per model, what that would have cost at
API list prices, and what the logs could not see.
```

The scanner is standard-library Python. No install, no dependencies, nothing leaves your machine. The agent
finds [AGENTS.md](AGENTS.md) in the clone and follows it, so the report comes back on an honest basis with the
gaps named.

## What you get

The output below is from a synthetic machine: six months of Claude Code with only the last month of
transcripts left, and three months of Codex. [`docs/make_example.py`](docs/make_example.py) builds it and
regenerates this output and the chart; add `--keep ./example` to keep the
whole report and look through it.

```console
$ token-usage-graph report --prices
total 6.67B tokens  ·  claude-code 6.14B · codex 0.53B
by kind: cache-corrected 4.47B · transcript 2.20B
by month: 2026-03 0.21B · 2026-04 0.35B · 2026-05 1.11B · 2026-06 1.41B · 2026-07 1.73B · 2026-08 1.87B

by model (5 in total, top 10; --all-models for every one):
  claude-opus-5                 3.35B  50.2%
  claude-sonnet-5               1.49B  22.3%
  claude-haiku-4-5-20251001     0.75B  11.2%
  claude-opus-4-6               0.56B   8.4%
  gpt-5.6-terra                 0.53B   7.9%

sources found: 3; checked and absent: 6 (both listed in census-summary.json)
  no surviving transcripts to measure a duplication factor for claude-opus-4-6; their cache rows use the default 2.2
  no token record: .claude 2026-03-02..2026-03-08 (34 prompts on 7 days)
wrote ./token-usage-graph/census.csv and census-summary.json

at API list prices: $5,267, of which $3,556 (68%) rests on estimated rows
cost by month: 2026-03 $214 · 2026-04 $367 · 2026-05 $847 · 2026-06 $1,089 · 2026-07 $1,336 · 2026-08 $1,413
cost by model: claude-opus-5 $3,477 · claude-sonnet-5 $617 · claude-opus-4-6 $581 · gpt-5.6-terra $437 · claude-haiku-4-5 $155
wrote ./token-usage-graph/by-source.png  (6.7B tokens across 2 sources)
  prices: https://platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-21)
          https://developers.openai.com/api/docs/pricing (checked 2026-12-15)
wrote ./token-usage-graph/by-model.png  (6.7B tokens across 5 models)
  prices: https://platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-21)
          https://developers.openai.com/api/docs/pricing (checked 2026-12-15)
```

![Tokens per month on the synthetic machine, stacked by source, with counted and estimated bars distinguished](docs/example.png)

Four files land in the output directory.

| File | Contents |
| --- | --- |
| `by-source.png` | tokens per month, one colour per tool and config directory |
| `by-model.png` | the same months, one colour per model |
| `census.csv` | one row per day, tool, config, model and kind, with every token bucket |
| `census-summary.json` | totals by tool, config, model, month and kind; coverage; gaps; with `--prices`, the cost by month and by model, how much of it rests on estimates, and the price sources |

The summary holds counts only: no prompt text and no file contents, and it lists paths under your home directory
as `~/...`. It is safe to share.

## Why the number is right

Three corrections separate a true count from a plausible one. They are the reason this exists.

**Each API call is counted once.** Claude Code writes one transcript line per content block, and each line
carries the whole call's `usage`, so summing lines counts a call once per block. Lines are deduplicated by
`(message.id, requestId)`, keeping the line with the most output, because an earlier line of the same call
sometimes carries a partial output count.

**Pruned history is repaired, not dropped.** Claude Code's `/usage` Stats tab and its `stats-cache.json` add up
every line, so they read high too. Independent reports put the inflation at roughly 1.7x to 2.5x
([anthropics/claude-code#91775](https://github.com/anthropics/claude-code/issues/91775),
[#94224](https://github.com/anthropics/claude-code/issues/94224)). The cache keeps a day after its transcripts
are deleted, so for older days it is the only record left. For each day and model, this tool compares the cache
with the transcript lines that survive, on the cache's own day (UTC). Whatever the surviving lines do not account
for was pruned, and that part is divided by the duplication factor measured per model from your remaining
transcripts. A model with no transcripts left gets the default factor (2.2, `--default-factor`), and the run
names it. Repaired rows are marked `cache-corrected` and drawn tinted. Only the two cache formats checked against
Claude Code are read (version 4, and version 5 with `dailyModelTokensVersion` 5). Any other cache is skipped and
named, because a fix for #91775 could store rows that are already counted once per call.

A repaired day is an estimate. The factor varies with how many blocks each response had, and it is measured on
recent transcripts but applied to older days, which assumes Claude Code wrote transcripts the same way then.

**Sub-agents are not counted twice.** Codex keeps a running total per thread, and a spawned sub-agent inherits
its parent's running total. Summing threads counts every sub-agent's work twice. Per-response usage is used
instead. On one real session with sixteen sub-agents, summing threads doubled the count.

Then the honest part. Where a prompt log shows you were working but no token record survives, the summary
lists the window and the prompt count, so you can size what is missing. Where the stats cache's lifetime
totals exceed its own dated series, the difference is reported as undated rather than dropped or assigned to a
day it did not happen on.

## What it reads

| Source | Where | Basis |
| --- | --- | --- |
| Claude Code | `~/.claude`, `$CLAUDE_CONFIG_DIR`, `~/.claude-*`, the desktop app's local sessions; a directory linked to another's transcripts is read once | deduplicated transcripts, plus the repaired stats cache for pruned days |
| Codex | `~/.codex/sessions`, `archived_sessions` | per-response usage |
| Cline, Roo Code, Kilo Code | VS Code-family `globalStorage/*/tasks/*/ui_messages.json` | completed `api_req_started` entries |
| Goose | `~/.local/share/goose/sessions/sessions.db` | accumulated per session |
| Aider | `~/.aider/analytics.jsonl` | `message_send` events |
| Gemini CLI | `~/.gemini/tmp/*/chats/session-*.json` | per message |
| OpenCode | `~/.local/share/opencode/opencode.db` | per message |
| Continue | `~/.continue/dev_data/*/tokensGenerated.jsonl` | per generation |

Every source is optional. A missing one is listed as checked and absent, so an empty result is never mistaken
for zero usage.

## What you will actually have

Less than you might hope. The two Claude Code stores age very differently.

| Store | Retention | What survives |
| --- | --- | --- |
| Claude Code transcripts | `cleanupPeriodDays`, default **30**, by file age | one high-resolution month: every call, model and cache bucket |
| Claude Code stats cache | kept until you delete it, but its daily series can be rebuilt (below) | a coarser tail back towards first use |
| Codex rollouts | no documented pruning | seven months intact on the machine this was built on |

A typical run therefore gives a detailed recent month and a coarser history behind it. If you have never
changed `cleanupPeriodDays`, anything older than about 30 days comes from the stats cache and is tinted on the
chart.

**Keep a copy of `stats-cache.json`.** In the Claude Code 2.1.273 bundle, a cache whose
`dailyModelTokensVersion` is older than the current one (5) has its daily series rebuilt from the transcripts
still on disk the next time Claude Code computes all-time stats, and the rebuilt series is saved. Days whose
transcripts are gone drop out of it. Their tokens stay in the lifetime totals, which this tool then reports as
undated, but their dates cannot be recovered. A cache last written by an older build, such as a version 4 file,
is rebuilt this way. [#94479](https://github.com/anthropics/claude-code/issues/94479) asks about the same path.

```bash
cp ~/.claude/stats-cache.json ~/stats-cache-$(date +%F).json
```

Pro and Max plans do have an official view. `/usage` in Claude Code (alias `/stats`) shows plan usage bars,
activity stats and a usage breakdown. What those plans lack is the organisation analytics dashboard that Team
and Enterprise owners get. Because the Stats tab counts every transcript line, expect its token totals to read
roughly twice what this tool reports.

## Per model

Every row carries its model, so one scan answers which models you are actually using:

```bash
token-usage-graph chart out/by-model.png out/census.csv --by model --prices
```

`--by` takes `source` (each config directory separately, the default), `tool` (all Claude Code together), or
`model`. The by-model view is usually the interesting one. It shows the migration from one model generation to
the next, and how much of the bill a single model carries.

## Prices are dated

`--prices` values each row at the list price in force on the day the tokens were spent. That matters. OpenAI
cut GPT-5.6 Terra and Luna permanently on 2026-07-30 and GPT-5.6 Sol promotionally from 2026-08-21, so a July
token and a September token on the same model are worth different amounts. Anthropic has kept per-model prices
stable since each launch, so for Claude the model id already stands in for the period.

The table is [`pricing.py`](src/token_usage_graph/pricing.py). Every entry carries the date it took effect and
a source URL, and the chart prints those sources under the totals.

A model with no published rate stays unpriced. It is never valued at a neighbour's rate, because a substituted
number looks like an answer and nobody re-opens an answer. The run says what it could not value and why.

A subscription is not billed at these rates. The list-price figure answers what the same tokens would have cost
on the API, which is a different and usually much larger number than what you paid.

## What your logs cost against the weekly limit

No Python to hand? [What your Claude week buys](https://marliechorgan.github.io/token-usage-graph/) runs the same formula in your browser: split a week between models and see what it buys, check whether you will run out before the reset, or drop your own Claude Code transcripts on it. It reads only the files you give it, and makes no network requests.

On a Pro, Max or Ultra subscription the number that runs out is the weekly limit, and it does not count tokens.
Anthropic publishes no formula for it. People who log the meter have fitted one, and three independent write-ups
agree on it. For each API call:

```text
units = model weight × (input + 1.25 × cache write + 5 × output + 0.025 × cache read)
```

The model weights are Haiku 4.5 and 5.5 1, Sonnet 5 and 5.5 1.5, Opus 5.5 2.2, Opus 5 2.75, Fable 5.1 10 and
Fable 5.2 7.9. One percent of a Max 20x week is about 11.3M units. Sources: tksfjt1024 on
[Zenn](https://zenn.dev/tksfjt1024/articles/25c0ab111c277c) (1 Oct 2026; the weights in force from about
18 Sep 2026), [iRonin](https://www.ironin.it/blog/claude-usage-limit-token-costs.html) (28 Nov 2026) and
SemiAnalysis (5 Oct and 3 Dec 2026). This is a reverse-engineered fit, not anything Anthropic states, and
Anthropic can change the real rule at any time. The table is dated in
[`meter.py`](src/token_usage_graph/meter.py), like the price table, so a change can be added rather than
overwritten.

```bash
token-usage-graph meter                     # or: python3 src/token_usage_graph/meter.py
```

It applies the formula to the same deduplicated calls the scan counts and splits the estimated use by model,
project, day, source (main session or subagent) and token type. The token-type split is the number people get
wrong. Cache reads are nearly all the tokens, often 95% or more, but at 0.025 each they are usually well under
half the units. Output and cache writes are what use up the week, so a raw token count is a poor guide to it.

A Claude model with no published weight gets the weight of its price tier (by list input price on the day) and
is marked estimated. A model with no weight and no list price is left out and listed, never guessed.

### Check the formula against your own meter

Claude Code passes the weekly meter to a status line script as `rate_limits.seven_day`
([documented fields](https://code.claude.com/docs/en/statusline)). This ten-line script logs a reading each time
the status line updates. Save it as `~/.claude/meter-statusline.py`:

```python
#!/usr/bin/env python3
# Claude Code status line that logs the weekly meter for `token-usage-graph meter --readings`.
import json, os, sys, time
week = (json.load(sys.stdin).get("rate_limits") or {}).get("seven_day") or {}
if "used_percentage" in week:
    config = (os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")).rstrip("/")
    with open(os.path.expanduser("~/.claude/meter-readings.jsonl"), "a") as fh:
        fh.write(json.dumps({"t": int(time.time()), "pct": week["used_percentage"],
                             "resets": week.get("resets_at"), "acct": os.path.basename(config)}) + "\n")
    print(f"week {week['used_percentage']:.0f}%")
```

Then point `statusLine` at it in `~/.claude/settings.json` (merge it into any status line you already have):

```json
{ "statusLine": { "type": "command", "command": "python3 ~/.claude/meter-statusline.py" } }
```

Each line of the file is `{"t": epoch seconds, "pct": percent used, "resets": epoch seconds, "acct": config dir}`.
`acct` is optional. When present, a reading is matched only with the calls from the config directory of that
name; `--ignore-acct` counts every config directory against one meter, which is right when one account is used
from several, or from the desktop app. Nothing calls any endpoint: the readings come from Claude Code's own
status line input.

After a few days of normal use:

```bash
token-usage-graph meter --readings ~/.claude/meter-readings.jsonl --self-check
```

The output below is from a synthetic account charged by the formula at the public pool, with whole-percent
readings every ten minutes on weekdays. `python3 docs/make_example.py --meter` regenerates it.

```console
$ token-usage-graph meter --readings ~/.claude/meter-readings.jsonl --self-check
Estimated weekly-limit use from your logs. Anthropic publishes none of this: the formula is the
community's fit to logged meter readings and can change without notice. Sources:
  https://zenn.dev/tksfjt1024/articles/25c0ab111c277c (tksfjt1024, 1 Oct 2026)
  https://www.ironin.it/blog/claude-usage-limit-token-costs.html (iRonin, 28 Nov 2026)
  SemiAnalysis (5 Oct and 3 Dec 2026)

9,697 calls, 2026-11-02..2026-11-13: 679.8M units (public pool 11.3M units per 1% of a Max 20x week)
last 7 days of logs: 361.7M units, about 32.0% of a Max 20x week at the public pool

by token type     tokens   share  |  units   share
  input             0.2M    0.0%  |    0.4M    0.1%
  cache write      58.3M    2.3%  |  151.2M   22.2%
  cache read       2.45B   96.2%  |  126.8M   18.7%
  output           38.8M    1.5%  |  401.4M   59.0%

by model (5):
  claude-opus-5-5              435.0M   64.0%  weight 2.2
  claude-sonnet-5-5            103.2M   15.2%  weight 1.5
  claude-fable-5-2              81.9M   12.0%  weight 7.9
  claude-haiku-4-5-20251001     34.8M    5.1%  weight 1
  claude-sonnet-4-5             25.0M    3.7%  weight 1.5  (estimated: Sonnet tier by list price)

by source (2):
  main session    484.8M   71.3%
  subagent        195.1M   28.7%

by project (3):
  ~/site     228.8M   33.7%
  ~/infra    227.9M   33.5%
  ~/app      223.1M   32.8%

by day:
  2026-11-02     60.3M   5.34% of a Max 20x week
  2026-11-03     44.0M   3.89% of a Max 20x week
  2026-11-04     69.5M   6.15% of a Max 20x week
  2026-11-05     73.7M   6.52% of a Max 20x week
  2026-11-06     70.7M   6.25% of a Max 20x week
  2026-11-09     69.2M   6.12% of a Max 20x week
  2026-11-10     67.1M   5.94% of a Max 20x week
  2026-11-11     77.8M   6.89% of a Max 20x week
  2026-11-12     83.6M   7.40% of a Max 20x week
  2026-11-13     64.0M   5.67% of a Max 20x week
estimated by price tier, no published weight: claude-sonnet-4-5

Calibration: 20 bins of about 6 h between your meter readings
  (same weekly window, the meter never falls, no gap over 3 h)
  1 fall(s) in the meter were treated as resets: each breaks a chain and is never counted

  .claude: 20 bins in 10 chain(s), 60 meter points
    units per point: 11.33M  [5th-95th 10.89M, 11.81M], first half / second half 11.36M / 11.30M
    public pool 11.3M per point is inside that range

  meter points per bin, one scale per account     R2   leave-one-day-out error (points)
    formula units                                0.74     0.50
    raw tokens                                   0.27     0.85
    requests                                     0.26     0.86
  the formula predicts your meter better than a raw token or request count
  token types, variance inflation: input 45.7, cache write 43.3, cache read 1.6, output 1.4
  warning: your token types rise and fall together, so these readings cannot separate their
  weights; they test the formula as a whole, not each weight in it
  self-check: with meter moves shuffled across bins, R2 0.74 -> -0.87: collapsed, as it must
```

How it measures. The readings are cut into bins of about six hours (`--bin-hours`). A bin stays inside one weekly
window, never spans a gap of more than three hours between readings, and never spans a fall in the meter. A fall
is a reset, early or scheduled; it breaks the chain and is never counted as use. Within a chain the meter's
whole-percent rounding cancels, so the rounding error sits only at the ends.

How to read it.

- **Units per point** is your account's exchange rate, with a 5th–95th percentile range from resampling whole
  days. If the public 11.3M sits inside the range, your meter agrees with the published pool. The two halves
  should roughly agree; if they do not, something changed during the period.
- **The fit table** compares the formula with two plain baselines, raw tokens and request count, each with one
  scale per account. The leave-one-day-out error is in meter points per bin. If the formula does not beat both,
  your readings cannot tell it apart from a simpler rule, and the tool says so.
- **Variance inflation** shows whether the token types moved independently in your use. Above about 10, they
  rose and fell together, so the readings test the formula as a whole and cannot pin any one weight. That is
  the usual case.
- **The self-check** pairs each bin's logs with another bin's meter movement. The fit must collapse. If it does
  not, the fit above is not evidence of anything.

What it cannot see. claude.ai chat, the phone apps, Claude in Chrome and other machines all draw on the same
weekly meter and leave no log here. That use makes the meter move faster than your logs explain, so units per
point comes out below the true pool. A plan other than Max 20x has a different pool; the exchange rate you
measure is your own plan's.

## Beyond the local logs

Two optional importers reach past your own disk. Both write the same CSV shape, so one chart holds everything.

**Account-side API usage.** Needs an admin key. Organisation accounts only; an individual Pro or Max
subscription has no usage API.

```bash
export ANTHROPIC_ADMIN_KEY=...   # and/or OPENAI_ADMIN_KEY
token-usage-graph api --since 2026-01-01 --out ./out
token-usage-graph api --since 2026-01-01 --dry-run   # print the requests, send nothing
```

**Chat products.** Request a data export (claude.ai: Settings, Privacy, Export data. ChatGPT: Settings, Data
controls, Export data), then size it from text length:

```bash
token-usage-graph import ~/Downloads/conversations.json --out ./out --label "claude.ai personal"
```

Human text counts as input, assistant text as output, and the conversation so far as context re-read on each
turn. Attachments, images, tool calls and the hidden system prompt are not in an export, so this is a floor,
written as `export-estimate` and drawn tinted.

Then chart everything together:

```bash
token-usage-graph chart out/all.png out/census.csv out/census-api.csv out/census-export-*.csv --prices
```

## Install

It is not on PyPI yet, so install from GitHub:

```bash
pipx install git+https://github.com/marliechorgan/token-usage-graph
pipx inject token-usage-graph matplotlib   # only needed for the charts
```

Or run it from a clone with nothing installed:

```bash
git clone https://github.com/marliechorgan/token-usage-graph && cd token-usage-graph
python3 src/token_usage_graph/report.py --out ./out
```

From a clone, every `token-usage-graph <command>` below or above is `python3 src/token_usage_graph/<command>.py`, for example
`python3 src/token_usage_graph/chart.py out/by-model.png out/census.csv --by model`.

Only the chart needs matplotlib. The scanner, the importers and the pricing are standard library.

To use it as a Claude Code skill, clone it into your skills directory and ask in plain English:

```bash
git clone https://github.com/marliechorgan/token-usage-graph ~/.claude/skills/token-usage-graph
```

## What it cannot see

- Chat products, unless you import an export.
- API usage, unless you supply an admin key.
- Cloud-run sessions, and any other machine.
- Anything the tools have already pruned. The unrecorded-windows list tells you how much.
- Days the stats cache never recorded. The desktop app reads the cache but does not write it
  ([#87772](https://github.com/anthropics/claude-code/issues/87772)), so a day used only there is lost once its
  transcripts are pruned.
- Editors that keep no token log (Cursor, Copilot, Windsurf, Antigravity). Their own dashboards only.
- Batch, priority, fast-mode, long-context and negotiated rates. The price table is standard list pricing.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest        # 135 tests against synthetic fixtures; no real home directory is read
.venv/bin/python -m ruff check .
.venv/bin/python docs/make_example.py   # regenerate the example above and docs/example.png
.venv/bin/python docs/make_example.py --meter   # regenerate the weekly-limit example
```

Adding a tool is one scanner method and one test. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. See [LICENSE](LICENSE).
