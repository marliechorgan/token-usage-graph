"""Repairing Claude Code's stats cache for days whose transcripts were pruned.

Claude Code writes one transcript line per content block, each line carrying the whole call's usage, and its stats
cache adds up every line (anthropics/claude-code#91775, #94224). The cache outlives the transcripts, so for a pruned
day it is the only record left, and it is inflated. These tests write both files the way Claude Code 2.1.273 does,
leave out the transcripts its retention sweep would have deleted, and check that the repair lands on the
deduplicated count.
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from datetime import datetime, timezone

import pytest

from token_usage_graph import census

SURVIVING, PRUNED = "2026-09-01", "2026-08-10"

#: Content blocks per call, cycled. The models fan out differently, so one pooled factor would be wrong for both.
FAN_OUT = {"claude-opus-5": (1, 2, 3, 4, 2), "claude-sonnet-5": (1, 1, 2)}
#: Above census.MIN_CALLS_FOR_FACTOR, so each model's factor is measured rather than assumed.
CALLS_PER_DAY = 60
USAGE = {"input_tokens": 7, "output_tokens": 900, "cache_read_input_tokens": 80_000,
         "cache_creation_input_tokens": 3_000}
#: What one call really cost, however many lines it was written as.
CALL_TOKENS = sum(USAGE.values())
DAY_TOKENS = dict.fromkeys(FAN_OUT, CALLS_PER_DAY * CALL_TOKENS)

LIFETIME_NAMES = {"input_tokens": "inputTokens", "output_tokens": "outputTokens",
                  "cache_read_input_tokens": "cacheReadInputTokens",
                  "cache_creation_input_tokens": "cacheCreationInputTokens"}


def call_lines(call_id, model, stamp, fan_out, growing):
    """The transcript lines for one call: one per content block, all sharing the call's ids and usage.

    When ``growing``, earlier lines carry a partial output count and only the last is complete. Claude Code leaves
    a share of multi-line calls on disk like this.
    """
    lines = []
    for block in range(fan_out):
        usage = dict(USAGE)
        if growing and block < fan_out - 1:
            usage["output_tokens"] = 100 * (block + 1)
        lines.append({"type": "assistant", "timestamp": stamp, "requestId": f"req_{call_id}",
                      "uuid": f"uuid_{call_id}_{block}",
                      "message": {"id": f"msg_{call_id}", "model": model, "usage": usage}})
    return lines


def day_lines(day, first_call, hour=12):
    """One day of calls for both models, the same shape every day, so every day duplicates by the same factor."""
    lines, call_id = [], first_call
    for model, fan_outs in FAN_OUT.items():
        for i in range(CALLS_PER_DAY):
            fan_out = fan_outs[i % len(fan_outs)]
            lines += call_lines(call_id, model, f"{day}T{hour:02d}:00:00.000Z", fan_out,
                                growing=fan_out > 1 and i % 3 == 0)
            call_id += 1
    return lines


def write_session(config, name, lines):
    path = config / "projects" / "-demo" / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))


def write_stats_cache(config, lines):
    """stats-cache.json as Claude Code 2.1.273 writes it: every line added, per UTC day and model, all four buckets."""
    daily = defaultdict(lambda: defaultdict(int))
    lifetime = defaultdict(lambda: dict.fromkeys(LIFETIME_NAMES.values(), 0))
    for line in lines:
        model, usage = line["message"]["model"], line["message"]["usage"]
        day = line["timestamp"][:10]  # new Date(timestamp).toISOString().split("T")[0]
        daily[day][model] += sum(usage.values())
        for key, name in LIFETIME_NAMES.items():
            lifetime[model][name] += usage[key]
    config.mkdir(parents=True, exist_ok=True)
    (config / "stats-cache.json").write_text(json.dumps({
        "version": 5, "dailyModelTokensVersion": 5, "lastComputedDate": max(daily),
        "dailyModelTokens": [{"date": day, "tokensByModel": dict(models)} for day, models in sorted(daily.items())],
        "modelUsage": lifetime, "dailyActivity": [], "totalSessions": 0, "totalMessages": 0,
    }))
    return {day: dict(models) for day, models in daily.items()}


def tokens(rows, day, kind):
    return {row[3]: row[10] for row in rows if row[0] == day and row[4] == kind}


def test_a_pruned_day_is_repaired_to_its_deduplicated_count(tmp_path):
    config = tmp_path / ".claude"
    surviving, pruned = day_lines(SURVIVING, 0), day_lines(PRUNED, 1000)
    write_session(config, "surviving", surviving)
    # The pruned day's lines went into the cache before the retention sweep deleted its transcript.
    cache = write_stats_cache(config, surviving + pruned)
    assert all(cache[PRUNED][model] > DAY_TOKENS[model] * 1.3 for model in FAN_OUT)  # the cache is inflated

    rows, summary = census.Scanner(home=str(tmp_path)).run()

    assert tokens(rows, PRUNED, "cache-corrected") == DAY_TOKENS
    assert tokens(rows, SURVIVING, "transcript") == DAY_TOKENS
    assert tokens(rows, SURVIVING, "cache-corrected") == {}
    assert set(summary["claude_line_duplication_factor_measured"]) == set(FAN_OUT)
    assert summary["claude_models_with_assumed_factor"] == []


def test_a_partly_pruned_day_is_topped_up_with_only_what_was_pruned(tmp_path):
    config = tmp_path / ".claude"
    swept, resumed = day_lines(PRUNED, 0), day_lines(PRUNED, 1000)
    # A session resumed later outlives the sweep; one last written that day does not.
    write_session(config, "resumed", resumed)
    write_stats_cache(config, swept + resumed)

    rows, _ = census.Scanner(home=str(tmp_path)).run()

    assert tokens(rows, PRUNED, "transcript") == DAY_TOKENS
    assert tokens(rows, PRUNED, "cache-corrected") == DAY_TOKENS


@pytest.mark.parametrize("version, rows_version", [(5, None), (5, 6), (6, 6), (3, None)])
def test_a_cache_in_an_unchecked_format_is_skipped_and_named(tmp_path, version, rows_version):
    # A fix for #91775 could bump the format and store rows already counted once per call; dividing those again
    # would halve them. Only the two formats checked against Claude Code are used.
    config = tmp_path / ".claude"
    surviving, pruned = day_lines(SURVIVING, 0), day_lines(PRUNED, 1000)
    write_session(config, "surviving", surviving)
    write_stats_cache(config, surviving + pruned)
    path = config / "stats-cache.json"
    data = json.loads(path.read_text())
    data["version"] = version
    if rows_version is None:
        del data["dailyModelTokensVersion"]
    else:
        data["dailyModelTokensVersion"] = rows_version
    path.write_text(json.dumps(data))

    rows, summary = census.Scanner(home=str(tmp_path)).run()

    assert [row for row in rows if row[4] == "cache-corrected"] == []
    assert "not checked" in summary["claude_stats_caches"][".claude"]["skipped"]


@pytest.fixture
def utc_plus_nine():
    """Run in UTC+9, where an evening UTC call falls on the next local day."""
    if not hasattr(time, "tzset"):
        pytest.skip("needs time.tzset")
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "JST-9"  # POSIX form, so no timezone database is needed
    time.tzset()
    try:
        assert time.timezone == -9 * 3600
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


def test_the_cache_is_matched_to_transcripts_by_utc_day(tmp_path, utc_plus_nine):
    config = tmp_path / ".claude"
    lines = day_lines(SURVIVING, 0, hour=20)  # 05:00 the next morning, local time
    write_session(config, "evening", lines)
    write_stats_cache(config, lines)

    rows, summary = census.Scanner(home=str(tmp_path)).run()

    assert [row for row in rows if row[4] == "cache-corrected"] == []
    assert summary["total_tokens"] == sum(DAY_TOKENS.values())


def test_a_config_dir_linked_to_another_is_read_once(tmp_path):
    config = tmp_path / ".claude"
    write_session(config, "surviving", day_lines(SURVIVING, 0))
    prompt_ms = int(datetime(2026, 9, 1, 12, tzinfo=timezone.utc).timestamp() * 1000)
    (config / "history.jsonl").write_text(json.dumps({"timestamp": prompt_ms, "display": "a prompt"}) + "\n")
    alone = census.Scanner(home=str(tmp_path)).run()[1]

    # A second account's config dir that shares the first one's transcripts and prompt log.
    mirror = tmp_path / ".claude-b"
    mirror.mkdir()
    try:
        (mirror / "projects").symlink_to(config / "projects", target_is_directory=True)
        (mirror / "history.jsonl").symlink_to(config / "history.jsonl")
    except OSError:
        pytest.skip("symlinks are unavailable here")
    rows, summary = census.Scanner(home=str(tmp_path)).run()

    assert summary["claude_line_duplication_factor_measured"] == alone["claude_line_duplication_factor_measured"]
    assert summary["total_tokens"] == alone["total_tokens"] == sum(DAY_TOKENS.values())
    assert summary["unrecorded_windows"] == alone["unrecorded_windows"] == []
    assert {row[2] for row in rows} == {".claude"}
    assert summary["claude_duplicate_config_dirs"] == {".claude-b": ".claude"}


def _link_projects(mirror, config):
    mirror.mkdir(exist_ok=True)
    try:
        (mirror / "projects").symlink_to(config / "projects", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable here")


def test_a_linked_dirs_own_cache_still_repairs_its_pruned_days(tmp_path):
    """A seat merged into another after its transcripts were pruned: its cache is the only record of those days."""
    config = tmp_path / ".claude"
    write_session(config, "surviving", day_lines(SURVIVING, 0))
    seat = tmp_path / ".claude-b"
    write_stats_cache(seat, day_lines(PRUNED, 100_000))
    _link_projects(seat, config)
    rows, summary = census.Scanner(home=str(tmp_path)).run()
    repaired = tokens([r for r in rows if r[2] == ".claude-b"], PRUNED, "cache-corrected")
    for model, expected in DAY_TOKENS.items():
        assert repaired[model] == pytest.approx(expected, rel=0.02)
    assert summary["claude_duplicate_config_dirs"] == {".claude-b": ".claude"}
    assert ".claude-b" in summary["claude_stats_caches"]


def test_a_linked_cache_overlapping_the_owners_is_not_counted_twice(tmp_path):
    config = tmp_path / ".claude"
    write_session(config, "surviving", day_lines(SURVIVING, 0))
    pruned_lines = day_lines(PRUNED, 100_000)
    write_stats_cache(config, day_lines(SURVIVING, 0) + pruned_lines)
    alone = census.Scanner(home=str(tmp_path)).run()[1]["total_tokens"]
    seat = tmp_path / ".claude-b"
    write_stats_cache(seat, pruned_lines)
    _link_projects(seat, config)
    assert census.Scanner(home=str(tmp_path)).run()[1]["total_tokens"] == pytest.approx(alone, rel=1e-6)


def test_a_cache_file_linked_to_the_owners_is_read_once(tmp_path):
    config = tmp_path / ".claude"
    write_session(config, "surviving", day_lines(SURVIVING, 0))
    write_stats_cache(config, day_lines(SURVIVING, 0) + day_lines(PRUNED, 100_000))
    alone = census.Scanner(home=str(tmp_path)).run()[1]["total_tokens"]
    seat = tmp_path / ".claude-b"
    _link_projects(seat, config)
    (seat / "stats-cache.json").symlink_to(config / "stats-cache.json")
    assert census.Scanner(home=str(tmp_path)).run()[1]["total_tokens"] == alone
