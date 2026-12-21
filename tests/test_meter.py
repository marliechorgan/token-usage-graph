"""The weekly-limit meter: the formula, the report from logs, and calibration against synthetic meter readings.

Every log and reading here is generated from weights and a pool stated in this file, so a test can check that the
calibration recovers them, and that the checks built to fail do fail.
"""

from __future__ import annotations

import os
import random
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from tests.conftest import write_jsonl

from token_usage_graph import meter

REPO = Path(__file__).resolve().parents[1]

#: The rule the synthetic meter charges by, written out here rather than read from the module under test.
TRUE_WEIGHTS = {"claude-opus-5-5": 2.2, "claude-sonnet-5-5": 1.5, "claude-haiku-4-5-20251001": 1.0}
TRUE_COEFS = (1.0, 1.25, 0.025, 5.0)  # input, cache write, cache read, output
#: Units per meter point on the synthetic account: small, so a day moves the meter by whole points.
POOL = 200_000
START = datetime(2026, 10, 5, tzinfo=timezone.utc)  # a Monday, after the formula's date
DAYS = 10
WINDOW = timedelta(days=7)
#: A mid-window "reset for free": the meter falls to zero inside the same weekly window.
FREE_RESET = START + timedelta(days=3, hours=13)


def true_units(model, inp, cw, cr, out):
    return TRUE_WEIGHTS[model] * sum(c * x for c, x in zip(TRUE_COEFS, (inp, cw, cr, out)))


def make_calls(seed=3, constant_mix=False):
    """Calls 08:00-20:00 UTC each day. Each half-day has its own cache-read and output level, so the token types
    vary independently across bins and a wrong weight shows up in the fit."""
    rng = random.Random(seed)
    calls = []
    for d in range(DAYS):
        for half in (0, 1):
            cr_level = rng.choice((15_000, 60_000, 240_000))
            out_level = rng.choice((200, 800, 3_000))
            for hour in range(8 + 6 * half, 14 + 6 * half):
                per_hour = rng.randint(2, 20)
                for k in range(per_hour):
                    ts = START + timedelta(days=d, hours=hour, seconds=150 + k * (3000 // per_hour))
                    model = rng.choice(list(TRUE_WEIGHTS))
                    if constant_mix:
                        model, inp, cw, cr, out = "claude-opus-5-5", 10, 2_000, 50_000, 500
                    else:
                        inp = rng.randint(1, 50)
                        cw = rng.randint(0, 6_000)
                        cr = int(cr_level * rng.uniform(0.5, 1.5))
                        out = int(out_level * rng.uniform(0.5, 1.5))
                    calls.append((ts, model, inp, cw, cr, out))
    return calls


def write_home(home, calls, *, subagent_every=4):
    """Transcripts for the calls: each call written as two streamed lines (a partial and the final one)."""
    records = {}
    for i, (ts, model, inp, cw, cr, out) in enumerate(calls):
        stamp = ts.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        sub = i % subagent_every == 0
        session = f"-work-app/{ts:%Y%m%d}.jsonl" if not sub else f"-work-app/{ts:%Y%m%d}/subagents/agent-1.jsonl"
        usage = {"input_tokens": inp, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr}
        for part in (1, 0):  # a partial line with a lower output count first, then the final one
            records.setdefault(session, []).append({
                "type": "assistant", "timestamp": stamp, "requestId": f"req_{i}", "uuid": f"u_{i}_{part}",
                "isSidechain": sub,
                "message": {"id": f"msg_{i}", "model": model, "usage": {**usage, "output_tokens": out // (1 + part)}}})
    for session, recs in records.items():
        write_jsonl(home / ".claude/projects" / session, recs)


def make_readings(calls, *, pool=POOL, every_minutes=10, acct=None):
    """Whole-percent readings every 10 minutes while the account is active (08:00-20:00), as a status line logs."""
    events = sorted((ts, true_units(m, *t)) for ts, m, *t in calls)
    readings, used, i = [], 0.0, 0
    window_start = START
    t = START
    reset_done = False
    end = START + timedelta(days=DAYS)
    while t < end:
        while i < len(events) and events[i][0] < t:
            used += events[i][1]
            i += 1
        if t >= window_start + WINDOW:
            window_start += WINDOW
            used = 0.0
        if not reset_done and t >= FREE_RESET:
            used, reset_done = 0.0, True
        if 8 <= t.hour < 20 or (t.hour == 20 and t.minute == 0):
            rec = {"t": int(t.timestamp()), "pct": min(100, int(used / pool)),
                   "resets": int((window_start + WINDOW).timestamp())}
            if acct:
                rec["acct"] = acct
            readings.append(rec)
        t += timedelta(minutes=every_minutes)
    return readings


@pytest.fixture
def meter_home(tmp_path):
    calls = make_calls()
    home = tmp_path / "home"
    write_home(home, calls)
    readings = tmp_path / "readings.jsonl"
    write_jsonl(readings, make_readings(calls))
    return home, readings, calls


def calibrated(home, readings_path, hours=6.0):
    calls, info = meter.collect_calls(str(home))
    readings, _ = meter.load_readings(str(readings_path))
    bins, falls = meter.make_bins(readings, hours=hours)
    warnings = meter.attach(bins, calls, info)
    return calls, bins, falls, warnings


class TestFormula:
    def test_published_weights_match_the_exact_model(self):
        day = date(2026, 10, 1)
        assert meter.model_weight("claude-opus-5-5", day) == (2.2, "")
        assert meter.model_weight("claude-opus-5-5-20261001", day) == (2.2, "")
        assert meter.model_weight("claude-opus-5", day) == (2.75, "")
        assert meter.model_weight("claude-fable-5-2", day) == (7.9, "")
        assert meter.model_weight("claude-haiku-4-5-20251001", day)[0] == 1.0

    def test_an_unknown_model_falls_back_by_price_tier_and_says_so(self):
        day = date(2026, 10, 1)
        weight, how = meter.model_weight("claude-sonnet-4-5", day)  # $3 input: Sonnet tier
        assert weight == 1.5 and how.startswith("estimated")
        weight, how = meter.model_weight("claude-opus-4-1", day)  # $15 input: top tier
        assert weight == 10.0 and how.startswith("estimated")

    def test_a_new_model_is_marked_estimated_not_given_an_older_ones_published_weight(self):
        weight, how = meter.model_weight("claude-opus-5-6", date(2026, 12, 21))
        assert weight == 2.75 and how.startswith("estimated")

    def test_a_model_with_no_weight_and_no_price_is_left_out_not_guessed(self):
        weight, how = meter.model_weight("claude-something-new", date(2026, 10, 1))
        assert weight is None and "no list price" in how

    def test_every_formula_is_dated_and_sourced(self):
        for formula in meter.FORMULAS:
            assert isinstance(formula.since, date)
            assert formula.sources and all(formula.sources)


class TestLogs:
    def test_streamed_lines_and_copies_across_files_and_linked_dirs_count_once(self, tmp_path):
        calls = make_calls()[:50]
        home = tmp_path / "home"
        write_home(home, calls)
        # The same calls copied into a second session file (a resumed session), and a second config dir whose
        # projects folder is a link to the first.
        src = next((home / ".claude/projects/-work-app").glob("*.jsonl"))
        (src.parent / "copy.jsonl").write_text(src.read_text())
        (home / ".claude-b").mkdir()
        os.symlink(home / ".claude/projects", home / ".claude-b/projects")
        found, info = meter.collect_calls(str(home))
        assert len(found) == 50
        assert info["duplicate_config_dirs"] == {".claude-b": ".claude"}
        # The final line of each call (the larger output) is the one kept.
        by_ts = sorted(calls)
        assert sorted(c.output for c in found) == sorted(c[5] for c in by_ts)

    def test_split_by_source_and_token_type(self, meter_home):
        home, _, calls = meter_home
        found, _ = meter.collect_calls(str(home))
        s = meter.summarise(found)
        expected = sum(true_units(m, *t) for _, m, *t in calls)
        assert s["total_units"] == pytest.approx(expected)
        sub = sum(true_units(m, *t) for i, (_, m, *t) in enumerate(calls) if i % 4 == 0)
        assert s["by"]["source"]["subagent"] == pytest.approx(sub)
        shares = {name: (tok / sum(s["type_tokens"]), u / s["total_units"])
                  for name, tok, u in zip(meter.TOKEN_TYPES, s["type_tokens"], s["type_units"])}
        token_share, unit_share = shares["cache read"]
        assert token_share > 0.9 and unit_share < 0.5  # the number people get wrong

    def test_project_names_never_carry_the_home_path(self):
        assert meter.project_label("-Users-sam-code-app", "/Users/sam") == "~/code-app"
        assert meter.project_label("-Users-sam", "/Users/sam") == "~"
        assert meter.project_label("-srv-build", "/Users/sam") == "-srv-build"


class TestCalibration:
    def test_recovers_the_pool_it_was_generated_with(self, meter_home):
        home, readings, _ = meter_home
        _, bins, _, _ = calibrated(home, readings)
        result = meter.calibrate(bins)
        (account,) = result["accounts"].values()
        assert account["units_per_point"] == pytest.approx(POOL, rel=0.05)
        lo, hi = account["range"]
        assert lo <= POOL <= hi
        assert result["fits"]["formula units"][0] > 0.9

    def test_a_reset_breaks_the_chain_and_is_never_counted(self, meter_home):
        home, readings, _ = meter_home
        _, bins, falls, _ = calibrated(home, readings)
        assert falls == 2  # the free reset and the new weekly window
        assert all(b.dp >= 0 for b in bins)
        for cut in (FREE_RESET.timestamp(), (START + WINDOW).timestamp()):
            assert not any(b.t0 < cut < b.t1 for b in bins)

    def test_a_fall_alone_breaks_a_chain_even_inside_one_window(self):
        readings = {None: [(0, 10, 1e9), (3600, 12, 1e9), (7200, 3, 1e9), (10800, 5, 1e9)]}
        bins, falls = meter.make_bins(readings, hours=1)
        assert falls == 1
        assert [(b.p0, b.p1) for b in bins] == [(10, 12), (3, 5)]

    def test_unusable_reading_lines_are_counted_not_fatal(self, tmp_path):
        path = tmp_path / "r.jsonl"
        path.write_text('{"t": 1, "pct": 2, "resets": 9}\nnot json\n{"pct": 3}\n{"t": 2, "pct": "x"}\n'
                        '[1, 2]\n{"t": 3, "pct": 4, "acct": ["odd"]}\n\n')
        readings, skipped = meter.load_readings(str(path))
        assert skipped == 4
        assert readings == {None: [(1.0, 2.0, 9.0)], "['odd']": [(3.0, 4.0, 0.0)]}

    def test_a_gap_over_three_hours_breaks_a_chain(self):
        readings = {None: [(0, 10, 1e9), (3600, 12, 1e9), (3600 + 4 * 3600, 30, 1e9), (3600 + 5 * 3600, 31, 1e9)]}
        bins, _ = meter.make_bins(readings, hours=1)
        assert [(b.p0, b.p1) for b in bins] == [(10, 12), (30, 31)]

    def test_the_formula_beats_token_and_request_counts_here(self, meter_home):
        home, readings, _ = meter_home
        _, bins, _, _ = calibrated(home, readings)
        fits = meter.calibrate(bins)["fits"]
        assert fits["formula units"][1] < fits["raw tokens"][1]
        assert fits["formula units"][1] < fits["requests"][1]

    # -- the two checks that must fail ----------------------------------------------------------------------
    def test_shuffling_the_meter_across_bins_collapses_the_fit(self, meter_home):
        home, readings, _ = meter_home
        _, bins, _, _ = calibrated(home, readings)
        real, shuffled = meter.shuffle_check(bins)
        assert real > 0.9
        assert shuffled < 0.3

    def test_wrong_weights_are_rejected(self, meter_home):
        # The March-2026 rule charged a cache read at 0.58 of an input token. Fitted to a meter that charges 0.025,
        # it must fit clearly worse, or this method could not tell a wrong formula from the right one.
        home, readings, _ = meter_home
        _, bins, _, _ = calibrated(home, readings)
        right = meter.calibrate(bins)["fits"]["formula units"]
        wrong = meter.calibrate(bins, coefs=(1.0, 1.25, 0.58, 5.0))["fits"]["formula units"]
        assert wrong[0] < right[0] - 0.2
        assert wrong[1] > 2 * right[1]

    def test_collinear_token_types_are_flagged(self, tmp_path):
        calls = make_calls(constant_mix=True)
        home = tmp_path / "home"
        write_home(home, calls)
        readings = tmp_path / "r.jsonl"
        write_jsonl(readings, make_readings(calls))
        _, bins, _, _ = calibrated(home, readings)
        vif = meter.calibrate(bins)["vif"]
        assert max(vif.values()) > 10

    def test_readings_for_an_unknown_or_linked_account_are_skipped_with_a_reason(self, meter_home):
        home, _, calls = meter_home
        found, info = meter.collect_calls(str(home))
        readings = {".claude-gone": [(r["t"], r["pct"], r["resets"]) for r in make_readings(calls)]}
        bins, _ = meter.make_bins(readings)
        warnings = meter.attach(bins, found, info)
        assert bins == [] and "no transcripts" in warnings[0]


def test_meter_runs_from_a_clone_and_prints_both_parts(meter_home):
    home, readings, _ = meter_home
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "PYTHONPATH")}
    result = subprocess.run(
        [sys.executable, "-S", "src/token_usage_graph/meter.py", "--home", str(home),
         "--readings", str(readings), "--self-check"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "Anthropic publishes none of this" in out
    assert "by token type" in out and "units per point" in out
    assert "collapsed, as it must" in out


def test_readings_named_for_one_config_dir_use_only_its_calls(meter_home, tmp_path):
    home, _, calls = meter_home
    # A second config dir with a burst of traffic that must not land on the first account's meter.
    write_jsonl(home / ".claude-work/projects/-x/s.jsonl", [{
        "type": "assistant", "timestamp": "2026-10-05T10:00:00.000Z", "requestId": "rw", "message": {
            "id": "mw", "model": "claude-opus-5-5", "usage": {"input_tokens": 0, "output_tokens": 10_000_000}}}])
    found, info = meter.collect_calls(str(home))
    rows = [(r["t"], r["pct"], r["resets"]) for r in make_readings(calls)]
    bins, _ = meter.make_bins({".claude": list(rows)})
    warnings = meter.attach(bins, found, info)
    assert meter.calibrate(bins)["accounts"][".claude"]["units_per_point"] == pytest.approx(POOL, rel=0.05)
    assert any(".claude-work" in w and "--ignore-acct" in w for w in warnings)
    # Counted against one meter instead, the burst shows up.
    bins, _ = meter.make_bins({None: list(rows)})
    meter.attach(bins, found, info)
    assert meter.calibrate(bins)["accounts"][None]["units_per_point"] > 2 * POOL
