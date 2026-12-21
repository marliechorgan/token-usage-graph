#!/usr/bin/env python3
"""Regenerate the README's example output and docs/example.png from synthetic logs.

Nothing here reads a real home directory. The script writes a made-up machine into a temporary directory:
six months of Claude Code use whose transcripts survive for the last month only, a stats cache written the way
Claude Code writes it (every transcript line added under its UTC day), a prompt log that starts a week before
the cache does, and three months of Codex. It runs ``report`` against that directory, prints the console output
for the README, and copies the by-source chart to docs/example.png.

With ``--meter`` it instead builds two weeks of Claude Code use and the weekly meter readings a status line would
have logged for it, charged by the published formula at the public pool, and prints the ``meter`` output for the
README's weekly-limit section. That mode writes no files outside its temporary directory.

    python3 docs/make_example.py
    python3 docs/make_example.py --meter
    python3 docs/make_example.py --keep ./example    # also keep the made-up machine's full report there
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import random
import re
import shutil
import sys
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DOCS = Path(__file__).resolve().parent
sys.path.insert(0, str(DOCS.parent / "src"))

from token_usage_graph import meter, report

FIRST_PROMPT, CACHE_START, TRANSCRIPTS_FROM, LAST_DAY = (
    date(2026, 3, 2), date(2026, 3, 9), date(2026, 8, 1), date(2026, 8, 31))
#: Content blocks per call, cycled. Claude Code writes one transcript line per block.
FAN_OUT = (1, 2, 3, 2, 4, 1, 2)
USAGE = {"input_tokens": 6, "output_tokens": 800, "cache_read_input_tokens": 60_000,
         "cache_creation_input_tokens": 2_500}
RAMP = {3: 0.6, 4: 0.8, 5: 1.0, 6: 1.1, 7: 1.3, 8: 1.5}


def days(first, last):
    while first <= last:
        yield first
        first += timedelta(days=1)


def stamp(day):
    return f"{day.isoformat()}T13:00:00.000Z"


def claude_calls(day):
    """Calls per model on a day: one retired model before May, three current ones after."""
    busy = 1.0 if day.weekday() < 5 else 0.25
    plan = {"claude-opus-4-6": 300} if day < date(2026, 5, 1) else {
        "claude-opus-5": 450, "claude-sonnet-5": 200, "claude-haiku-4-5-20251001": 100}
    return {model: max(1, round(n * busy * RAMP[day.month])) for model, n in plan.items()}


def claude_lines(day):
    lines = []
    for model, calls in claude_calls(day).items():
        for i in range(calls):
            call = f"{day:%Y%m%d}_{model}_{i}"
            for block in range(FAN_OUT[i % len(FAN_OUT)]):
                lines.append({"type": "assistant", "timestamp": stamp(day), "requestId": f"req_{call}",
                              "uuid": f"uuid_{call}_{block}",
                              "message": {"id": f"msg_{call}", "model": model, "usage": dict(USAGE)}})
    return lines


def write_claude(home):
    config = home / ".claude"
    daily = defaultdict(lambda: defaultdict(int))
    lifetime = defaultdict(lambda: defaultdict(int))
    names = {"input_tokens": "inputTokens", "output_tokens": "outputTokens",
             "cache_read_input_tokens": "cacheReadInputTokens",
             "cache_creation_input_tokens": "cacheCreationInputTokens"}
    for day in days(CACHE_START, LAST_DAY):
        lines = claude_lines(day)
        for line in lines:
            model, usage = line["message"]["model"], line["message"]["usage"]
            daily[day.isoformat()][model] += sum(usage.values())
            for key, name in names.items():
                lifetime[model][name] += usage[key]
        if day >= TRANSCRIPTS_FROM:  # older transcripts are gone; only the cache remembers them
            session = config / "projects" / "-home-dev-app" / f"session-{day.isoformat()}.jsonl"
            session.parent.mkdir(parents=True, exist_ok=True)
            session.write_text("".join(json.dumps(line) + "\n" for line in lines))
    (config / "stats-cache.json").write_text(json.dumps({
        "version": 5, "dailyModelTokensVersion": 5, "lastComputedDate": LAST_DAY.isoformat(),
        "dailyModelTokens": [{"date": d, "tokensByModel": dict(m)} for d, m in sorted(daily.items())],
        "modelUsage": {m: dict(v) for m, v in lifetime.items()},
        "dailyActivity": [], "totalSessions": 0, "totalMessages": 0,
    }))
    prompts = []
    for day in days(FIRST_PROMPT, LAST_DAY):
        epoch_ms = int(datetime(day.year, day.month, day.day, 13, tzinfo=timezone.utc).timestamp() * 1000)
        prompts += [{"timestamp": epoch_ms, "display": "synthetic prompt"}] * (6 if day.weekday() < 5 else 2)
    (config / "history.jsonl").write_text("".join(json.dumps(p) + "\n" for p in prompts))


def write_codex(home):
    for day in days(date(2026, 6, 1), LAST_DAY):
        if day.weekday() >= 5:
            continue
        records = [{"timestamp": stamp(day), "type": "session_meta", "payload": {"model": "gpt-5.6-terra"}}]
        records += [{"timestamp": stamp(day), "type": "token_usage_record", "payload": {
            "response_id": f"resp_{day:%Y%m%d}_{i}",
            "usage": {"input_tokens": 40_000, "cached_input_tokens": 36_000, "output_tokens": 1_200}}}
            for i in range(round(150 * RAMP[day.month]))]
        rollout = home / ".codex" / "sessions" / f"{day:%Y/%m/%d}" / f"rollout-{day.isoformat()}.jsonl"
        rollout.parent.mkdir(parents=True, exist_ok=True)
        rollout.write_text("".join(json.dumps(r) + "\n" for r in records))


#: The meter example: models with their share of calls, the weight the synthetic meter charges, and a project.
METER_MODELS = (("claude-opus-5-5", 0.62, 2.2), ("claude-sonnet-5-5", 0.2, 1.5),
                ("claude-haiku-4-5-20251001", 0.1, 1.0), ("claude-fable-5-2", 0.03, 7.9),
                ("claude-sonnet-4-5", 0.05, 1.5))
METER_PROJECTS = ("app", "site", "infra")
METER_START = datetime(2026, 11, 2, tzinfo=timezone.utc)
METER_DAYS = 14
POOL = 11.3e6


def write_meter(home, readings_path):
    """Two weeks of calls, 09:00-19:00 UTC on weekdays, and a reading every 10 minutes while active."""
    rng = random.Random(7)
    encoded = re.sub(r"[^A-Za-z0-9]", "-", str(home))
    events, files = [], defaultdict(list)
    for d in range(METER_DAYS):
        day = METER_START + timedelta(days=d)
        if day.weekday() >= 5:
            continue
        for block in range(0, 10, 2):  # each two-hour block has its own cache-read and output level
            cache_read, output = rng.choice((80_000, 200_000, 400_000)), rng.choice((1_000, 3_000, 8_000))
            for minute in range(120):
                for second in range(0, 60, 15):  # a main session and its subagents: up to four calls a minute
                    if rng.random() > 0.4:
                        continue
                    ts = day + timedelta(hours=9 + block, minutes=minute, seconds=second)
                    model, weight = rng.choices([(m, w) for m, _, w in METER_MODELS],
                                                [share for _, share, _ in METER_MODELS])[0]
                    usage = {"input_tokens": rng.randint(1, 40), "cache_creation_input_tokens": rng.randint(0, 12_000),
                             "cache_read_input_tokens": int(cache_read * rng.uniform(0.6, 1.4)),
                             "output_tokens": int(output * rng.uniform(0.5, 1.5))}
                    events.append((ts, weight * (
                        usage["input_tokens"] + 1.25 * usage["cache_creation_input_tokens"]
                        + 5 * usage["output_tokens"] + 0.025 * usage["cache_read_input_tokens"])))
                    project = rng.choice(METER_PROJECTS)
                    sub = rng.random() < 0.3
                    name = f"{encoded}-{project}/{ts:%Y%m%d}" + ("/subagents/agent-1.jsonl" if sub else ".jsonl")
                    files[name].append({"type": "assistant", "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                                        "requestId": f"req_{len(events)}", "isSidechain": sub,
                                        "message": {"id": f"msg_{len(events)}", "model": model, "usage": usage}})
    for name, records in files.items():
        path = home / ".claude" / "projects" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
    # The weekly window resets on the second Monday at 00:00 UTC; the meter shows whole percents.
    reset, used, i, readings = METER_START + timedelta(days=7), 0.0, 0, []
    t = METER_START
    while t < METER_START + timedelta(days=METER_DAYS):
        while i < len(events) and events[i][0] < t:
            used += events[i][1]
            i += 1
        if t >= reset and reset < METER_START + timedelta(days=METER_DAYS):
            used, reset = 0.0, reset + timedelta(days=7)
        if t.weekday() < 5 and (9 <= t.hour < 19 or (t.hour == 19 and t.minute == 0)):
            readings.append({"t": int(t.timestamp()), "pct": int(used / POOL), "resets": int(reset.timestamp()),
                             "acct": ".claude"})
        t += timedelta(minutes=10)
    readings_path.write_text("".join(json.dumps(r) + "\n" for r in readings))


def meter_example() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        readings = Path(tmp) / "meter-readings.jsonl"
        write_meter(home, readings)
        console = io.StringIO()
        with contextlib.redirect_stdout(console):
            meter.main(["--home", str(home), "--readings", str(readings), "--self-check"])
    print("$ token-usage-graph meter --readings ~/.claude/meter-readings.jsonl --self-check")
    print(console.getvalue(), end="")
    return 0


def main() -> int:
    os.environ.pop("CLAUDE_CONFIG_DIR", None)  # the scanner reads it whatever home it is given
    if "--meter" in sys.argv[1:]:
        return meter_example()
    keep = os.path.abspath(sys.argv[sys.argv.index("--keep") + 1]) if "--keep" in sys.argv[1:-1] else None
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        write_claude(home)
        write_codex(home)
        work = Path(tmp) / "work"
        work.mkdir()
        console = io.StringIO()
        cwd = os.getcwd()
        os.chdir(work)
        try:
            with contextlib.redirect_stdout(console):
                report.main(["--home", str(home), "--out", "./token-usage-graph", "--prices"])
        finally:
            os.chdir(cwd)
        shutil.copyfile(work / "token-usage-graph" / "by-source.png", DOCS / "example.png")
        if keep:
            shutil.copytree(work / "token-usage-graph", keep, dirs_exist_ok=True)
    print("$ token-usage-graph report --prices")
    print(console.getvalue(), end="")
    print(f"\ncopied by-source.png to {DOCS / 'example.png'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
