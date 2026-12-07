#!/usr/bin/env python3
"""Pull token usage from the account-side APIs that expose it, as census rows. Standard library only.

===========  ==============================================================================================
Anthropic    ``GET /v1/organizations/usage_report/messages`` (Usage and Cost Admin API). Needs an Admin API
             key or another admin credential in ``ANTHROPIC_ADMIN_KEY``. Organisation accounts only: an
             individual Pro or Max subscription has no usage API.
OpenAI       ``GET /v1/organization/usage/completions`` (Usage API). Needs an admin key in
             ``OPENAI_ADMIN_KEY``. Covers API usage, not ChatGPT or Codex on a subscription.
===========  ==============================================================================================

Both are read in 31-day chunks grouped by model and written with ``kind="api-report"``. Keys are read from the
environment and never printed; ``--dry-run`` prints the requests that would be made and exits.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

__all__ = ["fetch_anthropic", "fetch_openai", "fold_anthropic", "fold_openai", "main"]

COLUMNS = ["day", "tool", "config", "model", "kind",
           "input", "cache_write", "cache_write_1h", "cache_read", "output", "total", "calls"]
ANTHROPIC_URL = "https://api.anthropic.com/v1/organizations/usage_report/messages"
OPENAI_URL = "https://api.openai.com/v1/organization/usage/completions"
USER_AGENT = "token-usage-graph/1.0 (+https://github.com/marliechorgan/token-usage-graph)"
CHUNK_DAYS = 31  # the daily-bucket maximum on both APIs


def http_get(url, headers, timeout=60):
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:400]
        raise SystemExit(f"HTTP {exc.code} from {url.split('?')[0]}: {body}") from None
    except urllib.error.URLError as exc:
        raise SystemExit(f"could not reach {url.split('?')[0]}: {exc.reason}") from None


def chunks(since, until, days=CHUNK_DAYS):
    start = since
    while start < until:
        end = min(start + timedelta(days=days), until)
        yield start, end
        start = end


def fold_anthropic(buckets, acc=None):
    """Fold usage_report buckets into acc[(day, model)] = [uncached, writes, writes_1h, reads, output, items]."""
    acc = defaultdict(lambda: [0] * 6) if acc is None else acc
    for bucket in buckets:
        day = bucket["starting_at"][:10]
        for result in bucket.get("results", []):
            creation = result.get("cache_creation") or {}
            one_hour = creation.get("ephemeral_1h_input_tokens", 0) or 0
            five_minute = creation.get("ephemeral_5m_input_tokens", 0) or 0
            entry = acc[(day, result.get("model") or "unknown")]
            entry[0] += result.get("uncached_input_tokens", 0) or 0
            entry[1] += one_hour + five_minute
            entry[2] += one_hour
            entry[3] += result.get("cache_read_input_tokens", 0) or 0
            entry[4] += result.get("output_tokens", 0) or 0
            entry[5] += 1
    return acc


def fold_openai(buckets, acc=None):
    """Fold usage/completions buckets into acc[(day, model)] = [uncached input, cached input, output, requests]."""
    acc = defaultdict(lambda: [0] * 4) if acc is None else acc
    for bucket in buckets:
        day = datetime.fromtimestamp(bucket["start_time"], timezone.utc).date().isoformat()
        for result in bucket.get("results", []):
            cached = result.get("input_cached_tokens", 0) or 0
            entry = acc[(day, result.get("model") or "unknown")]
            entry[0] += (result.get("input_tokens", 0) or 0) - cached
            entry[1] += cached
            entry[2] += result.get("output_tokens", 0) or 0
            entry[3] += result.get("num_model_requests", 0) or 0
    return acc


def anthropic_rows(acc):
    return [[day, "anthropic-api", "org", model, "api-report",
             e[0], e[1], e[2], e[3], e[4], e[0] + e[1] + e[3] + e[4], e[5]]
            for (day, model), e in sorted(acc.items())]


def openai_rows(acc):
    return [[day, "openai-api", "org", model, "api-report",
             e[0], 0, 0, e[1], e[2], e[0] + e[1] + e[2], e[3]]
            for (day, model), e in sorted(acc.items())]


def fetch_anthropic(since, until, key, dry_run=False):
    acc = defaultdict(lambda: [0] * 6)
    headers = {"x-api-key": key or "", "anthropic-version": "2023-06-01", "User-Agent": USER_AGENT}
    for start, end in chunks(since, until):
        page = None
        while True:
            query = urllib.parse.urlencode({"starting_at": f"{start}T00:00:00Z", "ending_at": f"{end}T00:00:00Z",
                                            "bucket_width": "1d", "limit": CHUNK_DAYS})
            url = f"{ANTHROPIC_URL}?{query}&group_by[]=model" + (f"&page={urllib.parse.quote(page)}" if page else "")
            if dry_run:
                print("GET", url)
                break
            payload = http_get(url, headers)
            fold_anthropic(payload.get("data", []), acc)
            if not payload.get("has_more"):
                break
            page = payload.get("next_page")
    return anthropic_rows(acc)


def fetch_openai(since, until, key, dry_run=False):
    acc = defaultdict(lambda: [0] * 4)
    headers = {"Authorization": f"Bearer {key or ''}", "User-Agent": USER_AGENT}
    for start, end in chunks(since, until):
        page = None
        while True:
            query = urllib.parse.urlencode({
                "start_time": int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp()),
                "end_time": int(datetime(end.year, end.month, end.day, tzinfo=timezone.utc).timestamp()),
                "bucket_width": "1d", "limit": CHUNK_DAYS, "group_by": "model",
            })
            url = f"{OPENAI_URL}?{query}" + (f"&page={urllib.parse.quote(page)}" if page else "")
            if dry_run:
                print("GET", url)
                break
            payload = http_get(url, headers)
            fold_openai(payload.get("data", []), acc)
            if not payload.get("has_more"):
                break
            page = payload.get("next_page")
    return openai_rows(acc)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", required=True, type=date.fromisoformat, help="first day, YYYY-MM-DD")
    parser.add_argument("--until", type=date.fromisoformat, default=date.today() + timedelta(days=1),
                        help="last day, exclusive (default: tomorrow)")
    parser.add_argument("--out", default=".", help="directory for census-api.csv")
    parser.add_argument("--dry-run", action="store_true", help="print the requests and exit")
    args = parser.parse_args(argv)

    anthropic_key = os.environ.get("ANTHROPIC_ADMIN_KEY")
    openai_key = os.environ.get("OPENAI_ADMIN_KEY")
    if not (anthropic_key or openai_key or args.dry_run):
        print("set ANTHROPIC_ADMIN_KEY and/or OPENAI_ADMIN_KEY in the environment, or use --dry-run",
              file=sys.stderr)
        return 2

    rows = []
    if anthropic_key or args.dry_run:
        rows += fetch_anthropic(args.since, args.until, anthropic_key, args.dry_run)
    if openai_key or args.dry_run:
        rows += fetch_openai(args.since, args.until, openai_key, args.dry_run)
    if args.dry_run:
        return 0

    os.makedirs(args.out, exist_ok=True)
    out_path = os.path.join(args.out, "census-api.csv")
    with open(out_path, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    by_tool = defaultdict(int)
    for row in rows:
        by_tool[row[1]] += row[10]
    summary = " · ".join(f"{k} {v / 1e9:.3f}B" for k, v in by_tool.items()) or "none"
    print(f"api-report tokens: {summary}  ·  wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
