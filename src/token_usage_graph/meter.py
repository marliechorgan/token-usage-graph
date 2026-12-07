#!/usr/bin/env python3
"""Estimate what your Claude Code logs cost against a subscription's weekly limit, and test the estimate.

Anthropic publishes no formula for the weekly limit and can change it at any time. People who log the meter have
fitted one, and the write-ups below agree on it. Per API call:

    units = model weight x (input + 1.25 x cache write + 5 x output + 0.025 x cache read)

with about 11.3 million units to 1% of a Max 20x week. Everything this module prints is that formula applied to
your deduplicated transcripts: an estimate under a reverse-engineered rule, not a figure from Anthropic.

Sources:
  tksfjt1024 on Zenn, 1 Oct 2026: https://zenn.dev/tksfjt1024/articles/25c0ab111c277c (the token weights and the
      model weights, in force from about 18 Sep 2026)
  iRonin, 28 Nov 2026: https://www.ironin.it/blog/claude-usage-limit-token-costs.html
  SemiAnalysis, 5 Oct and 3 Dec 2026 (plan values that imply about 11.3M units per point; Fable 5.2 at 3.6x Opus 5.5)

Two jobs. From the logs alone it splits the estimated meter use by model, project, day, source (main session or
subagent) and token type. Cache reads are nearly all the tokens and well under half the units, so a raw token
count is a poor guide to the limit. Given your own meter readings (``--readings``), it measures how many units one
point of your weekly meter took, and whether the formula predicts your meter better than a plain token or request
count does. ``--self-check`` shuffles the readings across bins to show the fit collapses, as it must.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import random
import re
import sys
from collections import defaultdict, namedtuple
from datetime import date, datetime, timezone

if not __package__:  # run as a file from a clone: make the package importable without installing it
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from token_usage_graph import census, pricing

__all__ = ["FORMULAS", "Bin", "calibrate", "collect_calls", "load_readings", "main", "make_bins", "model_weight"]

ZENN = "https://zenn.dev/tksfjt1024/articles/25c0ab111c277c (tksfjt1024, 1 Oct 2026)"
IRONIN = "https://www.ironin.it/blog/claude-usage-limit-token-costs.html (iRonin, 28 Nov 2026)"
SEMIANALYSIS = "SemiAnalysis (5 Oct and 3 Dec 2026)"

#: The order every token tuple below uses.
TOKEN_TYPES = ("input", "cache write", "cache read", "output")

#: One published version of the community formula. ``coefs`` follow TOKEN_TYPES; ``pool`` is units per 1% of a
#: Max 20x week; ``weights`` are keyed by model-id prefix (the longest matching prefix wins).
Formula = namedtuple("Formula", "since coefs pool weights sources")

FORMULAS = [
    Formula(
        since=date(2026, 9, 18),
        coefs=(1.0, 1.25, 0.025, 5.0),
        pool=11.3e6,
        weights={
            "claude-haiku-4-5": 1.0,
            "claude-haiku-5-5": 1.0,
            "claude-sonnet-5": 1.5,
            "claude-sonnet-5-5": 1.5,
            "claude-opus-5": 2.75,
            "claude-opus-5-5": 2.2,
            "claude-fable-5-1": 10.0,
            "claude-fable-5-2": 7.9,  # 3.6 x Opus 5.5: SemiAnalysis, iRonin
        },
        sources=(ZENN, IRONIN, SEMIANALYSIS),
    ),
]

#: A Claude model with no published weight gets the weight of its price tier, by list input price per million
#: tokens on the day, and its rows are marked estimated. A model with no list price either is left out and listed.
PRICE_TIERS = ((1.0, 1.0, "Haiku tier"), (3.0, 1.5, "Sonnet tier"), (5.0, 2.75, "Opus tier"),
               (math.inf, 10.0, "Fable tier"))

Call = namedtuple("Call", "ts day config model project subagent inp cache_write cache_read output weight estimated")


def formula_for(day):
    """The formula in force on a day; before the first one, the first one (the caller reports those calls)."""
    applicable = [f for f in FORMULAS if f.since <= day]
    return max(applicable, key=lambda f: f.since) if applicable else FORMULAS[0]


def _match(model, table):
    best = None
    for key in table:
        boundary = model.startswith(key) and not model[len(key):len(key) + 1].isalnum()
        if boundary and (best is None or len(key) > len(best)):
            best = key
    return best


def model_weight(model, day):
    """(weight, how) for a model on a date; weight None when the model has neither a weight nor a list price."""
    weights = formula_for(day).weights
    key = _match(model, weights)
    if key:
        return weights[key], ""
    rates = pricing.price_for(model, day)
    if rates is None:
        return None, "no published weight and no list price"
    for ceiling, weight, tier in PRICE_TIERS:
        if rates.input <= ceiling:
            return weight, f"estimated: {tier} by list price"
    return None, "no tier"  # unreachable: the last ceiling is infinite


def project_label(dirname, home):
    """Claude Code names a project dir after its path with every non-alphanumeric character as '-'. Show it
    relative to home so no user name is printed."""
    encoded = re.sub(r"[^A-Za-z0-9]", "-", home)
    if dirname == encoded:
        return "~"
    if dirname.startswith(encoded + "-"):
        return "~/" + dirname[len(encoded) + 1:]
    return dirname or "(none)"


# -- reading the logs ---------------------------------------------------------------------------------------
def collect_calls(home=None):
    """Every Claude Code API call in the transcripts, once, sorted by time.

    The same rules as the census: lines are deduplicated by ``(message.id, requestId)`` across every file and
    config dir, the line with the most output is the call's final usage, and a config dir that links to another's
    transcripts is read once. Returns (calls, info).
    """
    scanner = census.Scanner(home=home)
    roots = scanner.claude_roots()
    names, seen, weights = {}, {}, {}

    def intern(text):
        return names.setdefault(text, text)

    for label, _, root in roots:
        for path in census.find_jsonl(root):
            if path.endswith("audit.jsonl"):
                continue
            parts = os.path.relpath(path, root).split(os.sep)
            project = intern(project_label(parts[0], scanner.home) if len(parts) > 1 else "(none)")
            in_subagents_dir = "subagents" in parts[:-1]
            for line in census.read_lines(path):
                if b'"usage"' not in line or b'"assistant"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("type") != "assistant" or not rec.get("timestamp"):
                    continue
                message = rec.get("message") or {}
                usage = message.get("usage")
                model = message.get("model") or "unknown"
                if not isinstance(usage, dict) or model.startswith("<"):
                    continue
                # The census's key, hashed: a month of transcripts holds hundreds of thousands of calls, and two
                # 64-bit hashes colliding among a million keys is a one-in-ten-million event.
                key = hash((message.get("id"), rec.get("requestId"))
                           if (message.get("id") or rec.get("requestId")) else (rec.get("uuid"), None))
                output = usage.get("output_tokens") or 0
                previous = seen.get(key)
                if previous is not None and output <= previous.output:
                    continue
                day = census.local_day(rec["timestamp"])
                if (model, day) not in weights:
                    weights[(model, day)] = model_weight(model, date.fromisoformat(day))
                weight, how = weights[(model, day)]
                seen[key] = Call(
                    census.parse_iso(rec["timestamp"]).timestamp(), intern(day), label, intern(model), project,
                    bool(rec.get("isSidechain")) or in_subagents_dir,
                    usage.get("input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0,
                    usage.get("cache_read_input_tokens") or 0, output, weight, bool(how))
    calls = sorted(seen.values(), key=lambda c: c.ts)
    info = {"config_dirs": [label for label, _, _ in roots],
            "duplicate_config_dirs": scanner.summary.get("claude_duplicate_config_dirs", {}),
            "unweighted": {m: how for (m, _), (w, how) in weights.items() if w is None}}
    return calls, info


def components(call):
    """Model-weighted tokens per type (TOKEN_TYPES order); zeros for a model with no weight."""
    w = call.weight or 0.0
    return (w * call.inp, w * call.cache_write, w * call.cache_read, w * call.output)


# -- the report from logs alone --------------------------------------------------------------------------
def summarise(calls):
    by = {k: defaultdict(float) for k in ("model", "project", "day", "source")}
    tokens_by_model = defaultdict(int)
    type_tokens, type_units = [0] * 4, [0.0] * 4
    unweighted = defaultdict(int)
    estimated, before = set(), 0
    first_since = min(f.since for f in FORMULAS)
    for call in calls:
        tokens = (call.inp, call.cache_write, call.cache_read, call.output)
        if call.weight is None:
            unweighted[call.model] += sum(tokens)
            continue
        coefs = formula_for(date.fromisoformat(call.day)).coefs
        parts = [c * x for c, x in zip(coefs, components(call))]
        u = sum(parts)
        for i in range(4):
            type_tokens[i] += tokens[i]
            type_units[i] += parts[i]
        by["model"][call.model] += u
        by["project"][call.project] += u
        by["day"][call.day] += u
        by["source"]["subagent" if call.subagent else "main session"] += u
        tokens_by_model[call.model] += sum(tokens)
        if call.estimated:
            estimated.add(call.model)
        if date.fromisoformat(call.day) < first_since:
            before += 1
    return {"by": by, "tokens_by_model": tokens_by_model, "type_tokens": type_tokens, "type_units": type_units,
            "total_units": sum(type_units), "unweighted": dict(unweighted), "estimated": sorted(estimated),
            "calls_before_formula": before, "calls": len(calls)}


def fmt(value):
    return f"{value / 1e9:.2f}B" if value >= 1e9 else f"{value / 1e6:.1f}M"


def print_report(s, info, top=10):
    pool = FORMULAS[-1].pool
    total = s["total_units"]
    print("Estimated weekly-limit use from your logs. Anthropic publishes none of this: the formula is the")
    print("community's fit to logged meter readings and can change without notice. Sources:")
    for source in FORMULAS[-1].sources:
        print(f"  {source}")
    if not total:
        print("\nno Claude Code calls with a meter weight in the transcripts")
        return
    days = sorted(s["by"]["day"])
    print(f"\n{s['calls']:,} calls, {days[0]}..{days[-1]}: {fmt(total)} units "
          f"(public pool {pool / 1e6:.1f}M units per 1% of a Max 20x week)")
    last7 = sum(v for d, v in s["by"]["day"].items() if d > _shift(days[-1], -7))
    print(f"last 7 days of logs: {fmt(last7)} units, about {last7 / pool:.1f}% of a Max 20x week at the public pool")

    print("\nby token type     tokens   share  |  units   share")
    all_tokens = sum(s["type_tokens"]) or 1
    for name, tok, u in zip(TOKEN_TYPES, s["type_tokens"], s["type_units"]):
        print(f"  {name:<12} {fmt(tok):>9}  {tok / all_tokens:6.1%}  | {fmt(u):>7}  {u / total:6.1%}")

    def table(title, items, extra=None):
        ranked = sorted(items.items(), key=lambda kv: -kv[1])
        shown = ranked[:top] if top else ranked
        more = f", top {top}" if top and len(ranked) > top else ""
        print(f"\nby {title} ({len(ranked)}{more}):")
        width = max(len(str(k)) for k, _ in shown)
        for key, value in shown:
            note = extra(key) if extra else ""
            print(f"  {key!s:<{width}}  {fmt(value):>8}  {value / total:6.1%}{note}")

    def model_note(model):
        weight, how = model_weight(model, date.fromisoformat(days[-1]))
        return f"  weight {weight:g}" + (f"  ({how})" if how else "")

    table("model", s["by"]["model"], model_note)
    table("source", s["by"]["source"])
    table("project", s["by"]["project"])
    print("\nby day:")
    for day in days:
        value = s["by"]["day"][day]
        print(f"  {day}  {fmt(value):>8}  {value / pool:5.2f}% of a Max 20x week")
    for model, tokens in sorted(s["unweighted"].items(), key=lambda kv: -kv[1]):
        print(f"not counted: {model}, {fmt(tokens)} tokens ({info['unweighted'].get(model, 'no weight')})")
    if s["estimated"]:
        print(f"estimated by price tier, no published weight: {', '.join(s['estimated'])}")
    if s["calls_before_formula"]:
        print(f"{s['calls_before_formula']:,} calls predate {FORMULAS[0].since}, when the weights were different; "
              "they are valued at the earliest published weights")
    for label, owner in info["duplicate_config_dirs"].items():
        print(f"{label} links to the transcripts of {owner}; read once")


def _shift(day, n):
    return date.fromordinal(date.fromisoformat(day).toordinal() + n).isoformat()


# -- calibration against meter readings --------------------------------------------------------------------
class Bin:
    """The stretch between two meter readings of one account, and the logged traffic inside it."""

    __slots__ = ("acct", "comp", "day", "p0", "p1", "requests", "t0", "t1", "tokens")

    def __init__(self, acct, t0, t1, p0, p1):
        self.acct, self.t0, self.t1, self.p0, self.p1 = acct, t0, t1, p0, p1
        self.day = datetime.fromtimestamp(t0, timezone.utc).date().isoformat()
        self.comp, self.tokens, self.requests = [0.0] * 4, 0, 0

    @property
    def dp(self):
        return self.p1 - self.p0

    def units(self, coefs):
        return sum(c * x for c, x in zip(coefs, self.comp))


def load_readings(path):
    """{acct or None: [(t, pct, resets), ...]} from a JSONL file of ``{"t", "pct", "resets", "acct"}``.
    Returns (readings, skipped line count)."""
    readings, skipped = defaultdict(list), 0
    for line in census.read_lines(path):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            t, pct = float(rec["t"]), float(rec["pct"])
            resets = float(rec.get("resets") or 0)
        except (KeyError, TypeError, ValueError, AttributeError):
            skipped += 1
            continue
        if not (math.isfinite(t) and math.isfinite(pct)):
            skipped += 1
            continue
        acct = rec.get("acct")
        readings[acct if acct is None or isinstance(acct, str) else str(acct)].append((t, pct, resets))
    return dict(readings), skipped


def make_bins(readings, hours=6.0, max_gap_hours=3.0):
    """Cut each account's readings into bins: same weekly window, the meter never falls, no gap over
    ``max_gap_hours``, closed once a bin spans ``hours``. A fall is a reset: it breaks the chain and is never counted
    as use, negative or otherwise. A bin that starts at 99% or ends at 100% is dropped: a pinned meter cannot move.
    Returns (bins, falls)."""
    span, gap = hours * 3600, max_gap_hours * 3600
    bins, falls = [], 0
    for acct, raw in readings.items():
        points = sorted({t: (t, p, w) for t, p, w in raw}.values())  # one reading per timestamp
        falls += sum(1 for a, b in zip(points, points[1:]) if b[1] < a[1])
        i = 0
        while i < len(points) - 1:
            t0, p0, w0 = points[i]
            j = i
            while j + 1 < len(points):
                t, p, w = points[j + 1]
                if abs(w - w0) > 3600 or p < points[j][1] or t - points[j][0] > gap:
                    break
                j += 1
                if points[j][0] - t0 >= span:
                    break
            if j == i:
                i += 1
                continue
            t1, p1, _ = points[j]
            if p0 < 99 and p1 < 100 and t1 - t0 >= 0.5 * span:
                bins.append(Bin(acct, t0, t1, p0, p1))
            i = j
    bins.sort(key=lambda b: (str(b.acct), b.t0))
    return bins, falls


def attach(bins, calls, info):
    """Add each call's traffic to the bin of its account that contains it. Returns warnings."""
    warnings, by_acct = [], defaultdict(list)
    for b in bins:
        by_acct[b.acct].append(b)
    configs = set(info["config_dirs"])
    for acct, group in by_acct.items():
        if acct is None:
            if len(configs) > 1:
                warnings.append(f"readings carry no acct, so calls from all {len(configs)} config dirs are counted "
                                "against one meter")
            wanted = None
        elif acct in info["duplicate_config_dirs"]:
            warnings.append(f"{acct} shares the transcripts of {info['duplicate_config_dirs'][acct]}, so its calls "
                            "cannot be told apart; its readings are skipped")
            group.clear()
            continue
        elif acct not in configs:
            warnings.append(f"no transcripts from a config dir named {acct}; its readings are skipped")
            group.clear()
            continue
        else:
            wanted = acct
        starts = [b.t0 for b in group]
        for call in calls:
            if wanted is not None and call.config != wanted:
                continue
            j = bisect.bisect_right(starts, call.ts) - 1
            if j < 0 or call.ts >= group[j].t1:
                continue
            b = group[j]
            for k, x in enumerate(components(call)):
                b.comp[k] += x
            b.tokens += call.inp + call.cache_write + call.cache_read + call.output
            b.requests += 1
    named = {acct for acct, group in by_acct.items() if acct is not None and group}
    unmatched = sorted(configs - named) if named and None not in by_acct else []
    if unmatched:
        warnings.append(f"calls from {', '.join(unmatched)} are matched to no readings; if they share one account's "
                        "meter, rerun with --ignore-acct")
    bins[:] = [b for g in by_acct.values() for b in g]
    return warnings


def _percentile(values, q):
    values = sorted(values)
    if not values:
        return float("nan")
    pos = (len(values) - 1) * q / 100
    lo = int(pos)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


def _bootstrap_ratio(nums, dens, days, reps=1000, seed=0):
    """Day-block bootstrap of sum(nums)/sum(dens): resample whole days with replacement. 5th and 95th percentile."""
    by_day = defaultdict(lambda: [0.0, 0.0])
    for n, d, day in zip(nums, dens, days):
        by_day[day][0] += n
        by_day[day][1] += d
    blocks = list(by_day.values())
    rng, out = random.Random(seed), []
    for _ in range(reps):
        pick = [blocks[rng.randrange(len(blocks))] for _ in blocks]
        den = sum(p[1] for p in pick)
        if den > 0:
            out.append(sum(p[0] for p in pick) / den)
    return _percentile(out, 5), _percentile(out, 95)


def _fit_scores(groups):
    """One scale per account, through the origin: dp = k * x. ``groups`` is [(xs, ys, days), ...].
    Returns (pooled R2, leave-one-day-out RMSE in meter points per bin)."""
    sse = sst = sse_cv = 0.0
    n = 0
    for xs, ys, days in groups:
        sxx = sum(x * x for x in xs)
        sxy = sum(x * y for x, y in zip(xs, ys))
        k = sxy / sxx if sxx else 0.0
        mean = sum(ys) / len(ys)
        sse += sum((y - k * x) ** 2 for x, y in zip(xs, ys))
        sst += sum((y - mean) ** 2 for y in ys)
        day_xx, day_xy = defaultdict(float), defaultdict(float)
        for x, y, d in zip(xs, ys, days):
            day_xx[d] += x * x
            day_xy[d] += x * y
        for x, y, d in zip(xs, ys, days):
            rest_xx = sxx - day_xx[d]
            k_out = (sxy - day_xy[d]) / rest_xx if rest_xx > 0 else 0.0
            sse_cv += (y - k_out * x) ** 2
        n += len(ys)
    r2 = 1 - sse / sst if sst else float("nan")
    return r2, math.sqrt(sse_cv / n) if n else float("nan")


def _solve(a, b):
    """Solve a x = b by Gaussian elimination with partial pivoting; None when singular."""
    m = [[*row, v] for row, v in zip(a, b)]
    size = len(m)
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12 * max(1.0, max(abs(v) for row in m for v in row[:-1])):
            return None
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(size):
            if r != col:
                f = m[r][col] / m[col][col]
                m[r] = [v - f * p for v, p in zip(m[r], m[col])]
    return [m[r][-1] / m[r][r] for r in range(size)]


def collinearity(bins):
    """Variance inflation factor of each token type's weighted tokens across bins ({type: VIF}; inf when one type
    is an exact combination of the others). Types that never occur are left out."""
    cols = {name: [b.comp[i] for b in bins] for i, name in enumerate(TOKEN_TYPES)}
    cols = {k: v for k, v in cols.items() if any(v)}
    out = {}
    if len(cols) < 2 or len(bins) <= len(cols) + 1:
        return out
    # Standardise first so the normal equations stay well conditioned whatever the token scale.
    z = {}
    for k, v in cols.items():
        mean = sum(v) / len(v)
        sd = math.sqrt(sum((x - mean) ** 2 for x in v) / len(v))
        if sd == 0:
            continue
        z[k] = [(x - mean) / sd for x in v]
    for target, y in z.items():
        others = [v for k, v in z.items() if k != target]
        if not others:
            continue
        a = [[sum(p * q for p, q in zip(u, w)) for w in others] for u in others]
        b = [sum(p * q for p, q in zip(u, y)) for u in others]
        beta = _solve(a, b)
        if beta is None:
            out[target] = math.inf
            continue
        resid = sum((yy - sum(bb * o[i] for bb, o in zip(beta, others))) ** 2 for i, yy in enumerate(y))
        r2 = 1 - resid / len(y)  # standardised: total sum of squares is n
        out[target] = math.inf if r2 >= 1 - 1e-12 else 1 / (1 - r2)
    return out


def _groups(bins, value):
    by = defaultdict(lambda: ([], [], []))
    for b in bins:
        xs, ys, days = by[b.acct]
        xs.append(value(b))
        ys.append(b.dp)
        days.append(b.day)
    return [g for g in by.values() if len(g[1]) >= 2]


def calibrate(bins, coefs=None, reps=1000, seed=0):
    """Units per meter point with its day-block bootstrap range and halves, per account, plus the fit of meter
    movement on formula units against raw tokens and request counts."""
    coefs = coefs or FORMULAS[-1].coefs
    accounts = {}
    for acct in sorted({b.acct for b in bins}, key=str):
        group = sorted((b for b in bins if b.acct == acct), key=lambda b: b.t0)
        points = sum(b.dp for b in group)
        u = [b.units(coefs) for b in group]
        chains = sum(1 for i, b in enumerate(group) if i == 0 or abs(b.t0 - group[i - 1].t1) > 1)
        half = len(group) // 2

        def ratio(part_units, part_bins):
            moved = sum(b.dp for b in part_bins)
            return sum(part_units) / moved if moved else None

        accounts[acct] = {
            "bins": len(group), "chains": chains, "points": points,
            "units_per_point": sum(u) / points if points else None,
            "range": _bootstrap_ratio(u, [b.dp for b in group], [b.day for b in group], reps, seed) if points else None,
            "halves": (ratio(u[:half], group[:half]), ratio(u[half:], group[half:])),
        }
    fits = {
        "formula units": _fit_scores(_groups(bins, lambda b: b.units(coefs))),
        "raw tokens": _fit_scores(_groups(bins, lambda b: b.tokens)),
        "requests": _fit_scores(_groups(bins, lambda b: b.requests)),
    }
    return {"accounts": accounts, "fits": fits, "vif": collinearity(bins)}


def shuffle_check(bins, coefs=None, shuffles=20, seed=1):
    """Pair each bin's logged traffic with another bin's meter movement (within its account) and refit. Real signal
    must collapse. Returns (real R2, median shuffled R2)."""
    coefs = coefs or FORMULAS[-1].coefs
    groups = _groups(bins, lambda b: b.units(coefs))
    real = _fit_scores(groups)[0]
    rng, scores = random.Random(seed), []
    for _ in range(shuffles):
        shuffled = []
        for xs, ys, days in groups:
            ys = list(ys)
            rng.shuffle(ys)
            shuffled.append((xs, ys, days))
        scores.append(_fit_scores(shuffled)[0])
    return real, _percentile(scores, 50)


def print_calibration(result, bins, falls, skipped, warnings, hours, self_check=None):
    pool = FORMULAS[-1].pool
    print(f"\nCalibration: {len(bins)} bins of about {hours:g} h between your meter readings")
    print("  (same weekly window, the meter never falls, no gap over 3 h)")
    if falls:
        print(f"  {falls} fall(s) in the meter were treated as resets: each breaks a chain and is never counted")
    if skipped:
        print(f"  {skipped} reading line(s) without a usable t and pct were skipped")
    for w in warnings:
        print(f"  warning: {w}")
    if len(bins) < 4:
        print("  not enough clean bins to calibrate (need at least 4); log readings for longer")
        return
    for acct, a in result["accounts"].items():
        name = acct or "all config dirs"
        print(f"\n  {name}: {a['bins']} bins in {a['chains']} chain(s), {a['points']:g} meter points")
        if not a["units_per_point"]:
            print("    the meter did not move in these bins")
            continue
        lo, hi = a["range"]
        h1, h2 = a["halves"]
        halves = " / ".join("n/a" if h is None else f"{h / 1e6:.2f}M" for h in (h1, h2))
        print(f"    units per point: {a['units_per_point'] / 1e6:.2f}M  [5th-95th {lo / 1e6:.2f}M, {hi / 1e6:.2f}M], "
              f"first half / second half {halves}")
        where = "inside" if lo <= pool <= hi else ("above" if pool > hi else "below")
        print(f"    public pool {pool / 1e6:.1f}M per point is {where} that range")
    print("\n  meter points per bin, one scale per account     R2   leave-one-day-out error (points)")
    for name, (r2, cv) in result["fits"].items():
        print(f"    {name:<42} {r2:6.2f}   {cv:6.2f}")
    cv = {k: v[1] for k, v in result["fits"].items()}
    if cv["formula units"] < min(cv["raw tokens"], cv["requests"]):
        print("  the formula predicts your meter better than a raw token or request count")
    else:
        print("  your readings cannot tell the formula from a raw token or request count")
    vif = result["vif"]
    if vif:
        print("  token types, variance inflation: " + ", ".join(f"{k} {v:.1f}" for k, v in vif.items()))
        if max(vif.values()) > 10:
            print("  warning: your token types rise and fall together, so these readings cannot separate their\n"
                  "  weights; they test the formula as a whole, not each weight in it")
    if self_check is not None:
        real, shuffled = self_check
        verdict = ("collapsed, as it must" if real - shuffled >= 0.2
                   else "did NOT collapse, so the fit above is not evidence")
        print(f"  self-check: with meter moves shuffled across bins, R2 {real:.2f} -> {shuffled:.2f}: {verdict}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--home", default=None, help="scan this directory as the home directory (default: ~)")
    parser.add_argument("--readings", default=None,
                        help='JSONL of weekly meter readings {"t", "pct", "resets", "acct"} to calibrate against')
    parser.add_argument("--ignore-acct", action="store_true",
                        help="count every config dir's calls against every reading (one account used from several "
                             "config dirs or the desktop app)")
    parser.add_argument("--bin-hours", type=float, default=6.0, help="length of a calibration bin (default 6)")
    parser.add_argument("--self-check", action="store_true",
                        help="also shuffle the meter moves across bins and show the fit collapses")
    parser.add_argument("--top", type=int, default=10, help="rows per table (0 for all)")
    args = parser.parse_args(argv)
    if args.bin_hours <= 0:
        parser.error("--bin-hours must be positive")
    if args.readings and not os.path.exists(args.readings):
        parser.error(f"no readings file at {args.readings}")

    calls, info = collect_calls(args.home)
    print_report(summarise(calls), info, top=args.top)
    if args.readings:
        readings, skipped = load_readings(args.readings)
        if args.ignore_acct:
            readings = {None: [r for group in readings.values() for r in group]}
        bins, falls = make_bins(readings, hours=args.bin_hours)
        warnings = attach(bins, calls, info)
        result = calibrate(bins)
        check = shuffle_check(bins) if args.self_check and len(bins) >= 4 else None
        print_calibration(result, bins, falls, skipped, warnings, args.bin_hours, check)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
