# Contributing

The most useful contribution is support for another tool, and it is small: one scanner method and one test.
The second most useful is a price correction with a link to the vendor's published list.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
.venv/bin/python -m ruff check .
```

## Adding a tool

1. **Find where it writes usage.** Most agents keep it in one of three shapes: JSON Lines transcripts, a SQLite
   database, or a per-task JSON file. Read the tool's own source for the field names. A guessed field silently
   reads zero, which looks exactly like a working scan.
2. **Add a `scan_<tool>` method to `Scanner`** in
   [`src/token_usage_graph/census.py`](src/token_usage_graph/census.py). It must call `self.note(exists, path)`
   so the source is listed as found or checked-and-absent, return quietly when the source is missing or
   unreadable, call `self.add(...)` once per day and model, and never raise on malformed input. `run()` catches
   exceptions, but a scanner that raises loses its whole tool.
3. **Register it** in the tuple inside `Scanner.run()`.
4. **Add a label** to `TOOL_LABELS` in [`chart.py`](src/token_usage_graph/chart.py).
5. **Add a fixture and a test.** Put a small, exactly-known log in `tests/conftest.py` and assert exact numbers
   in `tests/test_census.py`. Tests never read a real home directory. Everything runs against
   `Scanner(home=tmp_path)`.
6. **Document it** in the README table and the `census.py` docstring.

## Adding or correcting a price

Prices live in [`src/token_usage_graph/pricing.py`](src/token_usage_graph/pricing.py). Each model has a list of
entries, oldest first. The first entry has no `since` and is the launch price. A later entry with a `since`
date takes effect from that day. Every entry needs a `source` URL and the date you checked it.

Add a price only from a vendor's published list. Please do not infer one from a bill, a credit rate card, or a
third-party comparison. If a model has no published per-token rate, leave it out; the tool reports unpriced
models rather than guessing, and that is the point.

## The rules

**One count per API call.** If a tool writes several lines per response, deduplicate. If it keeps a running
total, do not sum the running totals; find the per-response record. Both mistakes inflate by roughly 2x and
both look plausible.

**An estimate is labelled.** Anything that is not a direct count gets a `kind` outside `chart.COUNTED_KINDS`,
so the chart tints it. `cache-corrected` and `export-estimate` are the existing ones.

**Absence is reported, not assumed.** A missing source is listed in `sources_checked_absent`. A source that is
present but empty still counts as found. "We did not look" must never read as "there was nothing".

**Counts only.** No prompt text, no file contents, no absolute paths beyond config-directory names.

**Standard library only** outside `chart.py`. The scanner has to run on a stranger's machine with no install.

## Style

Ruff with the configuration in `pyproject.toml`, 120 columns. Comments explain why, especially where a shape is
not obvious: the duplication factor, the sub-agent inheritance, the dated prices. The value of this repository
is in those decisions, so they should still be readable a year from now.
