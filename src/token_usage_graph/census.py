#!/usr/bin/env python3
"""Count the tokens every AI coding tool on this machine has logged. Read-only, standard library only.

Local sources (each is skipped silently when absent; the summary lists what was found and what was checked):

===============  ===========================================================================================
Claude Code      ``<config>/projects/**/*.jsonl`` for ``~/.claude``, ``$CLAUDE_CONFIG_DIR`` and ``~/.claude-*``,
                 plus the macOS desktop app's local-agent sessions. One count per API call: lines are
                 deduplicated by ``(message.id, requestId)``. The app's stats cache fills in what pruned
                 transcripts no longer hold, compared per UTC day, the cache's own day. It sums every streamed
                 line (about two per call), so that part is divided by the per-model duplication factor
                 measured on this machine. A config dir that links to another's transcripts is read once.
Codex            ``~/.codex/sessions`` and ``archived_sessions``, per response. Codex's own per-thread totals
                 are inherited by spawned sub-agents and double count, so they are not used. Codex reports
                 cached input inside input.
Cline family     ``<editor>/User/globalStorage/<extension>/tasks/*/ui_messages.json`` — Cline, Roo Code, Kilo Code.
Goose            ``~/.local/share/goose/sessions/sessions.db``, accumulated per-session counts.
Aider            ``~/.aider/analytics.jsonl``, ``message_send`` events (present only when analytics logging is on).
Gemini CLI       ``~/.gemini/tmp/*/chats/session-*.json``, per message.
OpenCode         ``~/.local/share/opencode/opencode.db``, per message.
Continue         ``~/.continue/dev_data/*/tokensGenerated.jsonl``.
===============  ===========================================================================================

Writes ``census.csv`` (one row per day, tool, config, model and kind) and ``census-summary.json`` (totals,
coverage, the measured duplication factors, and the windows where prompts were logged but no tokens survive).
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone

__all__ = ["COLUMNS", "Scanner", "main"]

COLUMNS = [
    "day", "tool", "config", "model", "kind",
    "input", "cache_write", "cache_write_1h", "cache_read", "output", "total", "calls",
]

#: Assumed stats-cache line-duplication factor for models this machine has no transcripts for.
DEFAULT_DUPLICATION_FACTOR = 2.2

#: Minimum deduplicated calls before a measured duplication factor is trusted.
MIN_CALLS_FOR_FACTOR = 50

VSCODE_FAMILY = ("Code", "Code - Insiders", "Cursor", "Windsurf", "Kiro", "VSCodium", "Positron", "Trae")
CLINE_EXTENSIONS = (
    ("saoudrizwan.claude-dev", "cline"),
    ("rooveterinaryinc.roo-cline", "roo-code"),
    ("kilocode.kilo-code", "kilo-code"),
)


def parse_iso(ts) -> datetime:
    text = str(ts).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return datetime.fromisoformat(text[:19])


def local_day(ts) -> str:
    """Return the local calendar date for an ISO string, epoch second or epoch millisecond timestamp."""
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts).date().isoformat()
    dt = parse_iso(ts)
    return (dt if dt.tzinfo is None else dt.astimezone()).date().isoformat()


def utc_day(ts) -> str:
    """Return the UTC calendar date for an ISO timestamp: the day Claude Code's stats cache files a line under."""
    dt = parse_iso(ts)
    return (dt if dt.tzinfo is None else dt.astimezone(timezone.utc)).date().isoformat()


def read_lines(path):
    """Yield raw lines from a file. A file that cannot be opened or read yields nothing, so one unreadable
    transcript never aborts a scan — the scanner is best-effort over files other processes are still writing."""
    try:
        with open(path, "rb") as fh:
            yield from fh
    except OSError:
        return


def read_jsonl(path):
    """Yield each parseable JSON object in a JSON Lines file; malformed lines are skipped."""
    for line in read_lines(path):
        try:
            yield json.loads(line)
        except ValueError:
            continue


def find_jsonl(root):
    out = []
    for dirpath, _, files in os.walk(root):
        out += [os.path.join(dirpath, f) for f in files if f.endswith(".jsonl")]
    return out


def claude_usage_total(usage) -> int:
    return sum(usage.get(k) or 0 for k in
               ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"))


class Scanner:
    """Walks one home directory and collects token rows. Every scan method is independent and best-effort."""

    def __init__(self, home=None, use_stats_cache=True, default_factor=DEFAULT_DUPLICATION_FACTOR):
        self.home = os.path.abspath(os.path.expanduser(home or "~"))
        self.use_stats_cache = use_stats_cache
        self.default_factor = default_factor
        self.rows = []
        self.summary = {
            "basis": "one count per API call; cache-corrected rows are the stats cache divided by the "
                     "line-duplication factor measured on this machine, or by the default factor for the "
                     "models in claude_models_with_assumed_factor",
        }
        self.found = []
        self.absent = []

    # -- helpers ------------------------------------------------------------------------------------
    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def note(self, exists, path) -> bool:
        # The summary is meant to be shareable, so a path under the scanned home is listed as ~/..., without the
        # user's name in it.
        if path.startswith(self.home + os.sep):
            path = "~" + path[len(self.home):]
        (self.found if exists else self.absent).append(path)
        return exists

    def add(self, day, tool, config, model, kind, *, inp=0, cache_write=0, cache_write_1h=0,
            cache_read=0, output=0, calls=0, total=None):
        self.rows.append([
            day, tool, config, model or "unknown", kind,
            round(inp), round(cache_write), round(cache_write_1h), round(cache_read), round(output),
            round(inp + cache_write + cache_read + output if total is None else total), calls,
        ])

    # -- Claude Code --------------------------------------------------------------------------------
    def claude_roots(self):
        """Return (label, config dir or None, transcript root) for every Claude Code store found, each read once."""
        candidates = [self.path(".claude")]
        if os.environ.get("CLAUDE_CONFIG_DIR"):
            candidates.append(os.path.expanduser(os.environ["CLAUDE_CONFIG_DIR"]))
        candidates += sorted(glob.glob(self.path(".claude-*")))
        stores = []
        for d in dict.fromkeys(os.path.abspath(p) for p in candidates):
            projects = os.path.join(d, "projects")
            if self.note(os.path.isdir(projects), projects):
                stores.append((os.path.basename(d), d, projects))
        for d in sorted(glob.glob(self.path("Library/Application Support/Claude*/local-agent-mode-sessions"))):
            self.note(True, d)
            stores.append(("desktop:" + os.path.basename(os.path.dirname(d)), None, d))
        # A second account's config dir often links to the first one's transcripts. Reading them twice would
        # double the measured duplication factor, halve every repaired day, and list the same prompts as
        # unrecorded. A linked dir's own stats cache is still read, later: a config dir linked only after a merge
        # keeps the one record of its earlier transcripts there.
        roots, owners, duplicates = [], {}, {}
        self.linked_caches = []
        for label, config, root in stores:
            real = os.path.realpath(root)
            if real in owners:
                duplicates[label] = owners[real]
                self.linked_caches.append((label, config, owners[real]))
                continue
            owners[real] = label
            roots.append((label, config, root))
        self.summary["claude_duplicate_config_dirs"] = duplicates
        return roots

    def scan_claude(self, roots):
        """Deduplicate transcript lines to one row per API call and measure the stats cache's inflation.

        Returns the per-model duplication factors, and every line's tokens summed per config dir, UTC day and
        model as ``[input + output, all four buckets]``: the sums Claude Code's stats cache keeps, so the cache can
        be compared with what survives.
        """
        seen = {}
        raw = defaultdict(int)
        line_sums = defaultdict(lambda: [0, 0])
        for label, _, root in roots:
            for path in find_jsonl(root):
                if path.endswith("audit.jsonl"):
                    continue
                for line in read_lines(path):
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
                        continue  # synthetic assistant turns carry no real usage
                    tokens = claude_usage_total(usage)
                    raw[model] += tokens
                    line_sum = line_sums[(label, utc_day(rec["timestamp"]), model)]
                    line_sum[0] += (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
                    line_sum[1] += tokens
                    key = ((message.get("id"), rec.get("requestId"))
                           if (message.get("id") or rec.get("requestId")) else (rec.get("uuid"), None))
                    previous = seen.get(key)
                    # Keep the line with the most output: it is the final, complete usage for that call.
                    best = 0 if previous is None else (previous[2].get("output_tokens") or 0)
                    if previous is None or (usage.get("output_tokens") or 0) > best:
                        seen[key] = (label, local_day(rec["timestamp"]), usage, model)

        agg = defaultdict(lambda: [0] * 6)
        dedup, calls = defaultdict(int), defaultdict(int)
        for label, day, usage, model in seen.values():
            # Divide by the line that is counted. An earlier line of the same call can carry a partial output
            # count, so dividing by the first line seen would overstate the factor.
            dedup[model] += claude_usage_total(usage)
            calls[model] += 1
            creation = usage.get("cache_creation") or {}
            bucket = agg[(day, label, model)]
            for i, value in enumerate((
                usage.get("input_tokens") or 0,
                usage.get("cache_creation_input_tokens") or 0,
                creation.get("ephemeral_1h_input_tokens") or 0,
                usage.get("cache_read_input_tokens") or 0,
                usage.get("output_tokens") or 0,
            )):
                bucket[i] += value
            bucket[5] += 1
        for (day, label, model), b in sorted(agg.items()):
            self.add(day, "claude-code", label, model, "transcript",
                     inp=b[0], cache_write=b[1], cache_write_1h=b[2], cache_read=b[3], output=b[4], calls=b[5])

        factors = {m: raw[m] / dedup[m] for m in dedup if dedup[m] and calls[m] >= MIN_CALLS_FOR_FACTOR}
        self.summary["claude_line_duplication_factor_measured"] = {m: round(f, 2) for m, f in factors.items()}
        self.summary["claude_transcript_calls"] = len(seen)
        return factors, line_sums

    def scan_claude_stats_cache(self, roots, factors, line_sums):
        """Repair what the stats cache still holds and the transcripts no longer do.

        The cache adds every transcript line under its UTC day and never recomputes a past day, so once the
        retention sweep deletes a transcript, the cache is the only record of it. For each day and model, the part
        the surviving lines do not explain is the pruned part: all of a fully pruned day, some of a day whose
        sessions were only partly swept, none of a day that survives. That part is divided by the duplication
        factor, since the cache counted it once per line.
        """
        caches, assumed = {}, set()
        # (label the row goes under, config dir, label whose transcripts explain it). A linked dir's cache is
        # measured against its owner's transcripts and anything already repaired, so an overlap is not counted
        # twice; a cache file that is itself a link to one already read is skipped.
        sources = [(label, config, label) for label, config, _ in roots] + list(getattr(self, "linked_caches", []))
        repaired, read_caches = defaultdict(float), set()
        for label, config, lines_label in sources:
            path = os.path.join(config, "stats-cache.json") if config else None
            if not path or not self.note(os.path.exists(path), path):
                continue
            if os.path.realpath(path) in read_caches:
                continue
            read_caches.add(os.path.realpath(path))
            try:
                with open(path) as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            model_usage = data.get("modelUsage") or {}
            # The row formats checked against Claude Code: version 4 holds input+output per line, version 5 with
            # dailyModelTokensVersion 5 holds all four buckets per line (2.1.273). Anything else may mean something
            # else, such as rows already counted once per call after a fix, which dividing again would halve.
            row_format = (data.get("version"), data.get("dailyModelTokensVersion"))
            if row_format not in ((4, None), (5, 5)):
                caches[label] = {"skipped": f"version {row_format[0]}, dailyModelTokensVersion {row_format[1]}: "
                                            "a row format not checked against Claude Code, so none of it is used"}
                continue
            daily_has_all_buckets = row_format == (5, 5)
            used = []
            for row in data.get("dailyModelTokens") or []:
                day = row["date"]
                for model, value in (row.get("tokensByModel") or {}).items():
                    totals = model_usage.get(model)
                    if not totals:
                        continue
                    visible = totals["inputTokens"] + totals["outputTokens"]
                    everything = visible + totals["cacheReadInputTokens"] + totals["cacheCreationInputTokens"]
                    if not visible or not everything:
                        continue
                    # Before schema 5 the daily series held input+output only, so compare like with like.
                    explained = line_sums.get((lines_label, day, model), (0, 0))[1 if daily_has_all_buckets else 0]
                    pruned = value - explained
                    if pruned <= 0:
                        continue
                    scaled = pruned if daily_has_all_buckets else pruned * everything / visible
                    scaled -= repaired[(lines_label, day, model)]
                    if scaled <= 0:
                        continue
                    repaired[(lines_label, day, model)] += scaled
                    if model not in factors:
                        assumed.add(model)
                    corrected = scaled / factors.get(model, self.default_factor)
                    share = [totals["inputTokens"] / everything, totals["cacheCreationInputTokens"] / everything,
                             totals["cacheReadInputTokens"] / everything, totals["outputTokens"] / everything]
                    self.add(day, "claude-code", label, model, "cache-corrected",
                             inp=corrected * share[0], cache_write=corrected * share[1],
                             cache_read=corrected * share[2], output=corrected * share[3], total=corrected)
                    used.append(day)
            caches[label] = {
                "last_computed": data.get("lastComputedDate"), "version": data.get("version"),
                "days_used": len(set(used)), "first_day_used": min(used) if used else None,
                "last_day_used": max(used) if used else None,
                **self.reconcile_lifetime(data, model_usage, daily_has_all_buckets, factors),
            }
        self.summary["claude_stats_caches"] = caches
        self.summary["claude_line_duplication_factor_default"] = self.default_factor
        self.summary["claude_models_with_assumed_factor"] = sorted(assumed)

    def reconcile_lifetime(self, data, model_usage, daily_has_all_buckets, factors):
        """Compare the cache's cumulative per-model totals against the sum of its own daily series.

        ``modelUsage`` is a lifetime total and is never auto-cleaned; ``dailyModelTokens`` is the dated series
        the census actually reads. If the daily series has ever rolled over, the lifetime total is larger and
        that difference is real usage with no date attached. Measure it rather than assume it is zero: report
        it, so the census says how much it knows happened but cannot place on the chart.
        """
        lifetime_all, lifetime_visible = 0, 0
        for totals in model_usage.values():
            visible = totals.get("inputTokens", 0) + totals.get("outputTokens", 0)
            lifetime_visible += visible
            lifetime_all += visible + totals.get("cacheReadInputTokens", 0) + totals.get("cacheCreationInputTokens", 0)
        daily_sum = sum(sum((row.get("tokensByModel") or {}).values()) for row in data.get("dailyModelTokens") or [])
        # Compare like with like: before schema 5 the daily series held input+output only.
        comparable = lifetime_all if daily_has_all_buckets else lifetime_visible
        undated = max(comparable - daily_sum, 0)
        if not undated:
            return {"undated_lifetime_tokens": 0}
        scale = lifetime_all / comparable if comparable else 1
        average_factor = (sum(factors.values()) / len(factors)) if factors else self.default_factor
        return {
            "undated_lifetime_tokens": round(undated * scale / average_factor),
            "undated_lifetime_note": "the cache's lifetime per-model totals exceed the sum of its dated daily "
                                     "series; this much corrected usage is known to have happened but carries "
                                     "no date, so it is reported here and not charted",
        }

    #: Days of silence that end one unrecorded window and start the next.
    WINDOW_GAP_DAYS = 3

    def unrecorded_windows(self, roots):
        """Runs of days with prompts in a prompt log but no surviving token record, largest first."""
        recorded = defaultdict(set)
        for row in self.rows:
            if row[1] == "claude-code" and row[10] > 0:
                recorded[row[2]].add(row[0])
        windows = []
        for label, config, _ in roots:
            path = os.path.join(config, "history.jsonl") if config else None
            if not path or not os.path.exists(path):
                continue
            prompts = defaultdict(int)
            for entry in read_jsonl(path):
                ts = entry.get("timestamp")
                if ts is not None:
                    prompts[datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts).date()] += 1
            # Group the unrecorded days into runs, breaking whenever there is a gap of more than three days.
            runs = []
            for day in sorted(d for d in prompts if d.isoformat() not in recorded[label]):
                if runs and (day - runs[-1][-1]).days <= self.WINDOW_GAP_DAYS:
                    runs[-1].append(day)
                else:
                    runs.append([day])
            windows += [{"config": label, "start": run[0].isoformat(), "end": run[-1].isoformat(),
                         "active_days": len(run), "prompts": sum(prompts[d] for d in run)} for run in runs]
        return sorted(windows, key=lambda w: -w["prompts"])

    # -- Codex --------------------------------------------------------------------------------------
    def scan_codex(self):
        files = []
        for sub in ("sessions", "archived_sessions"):
            path = self.path(".codex", sub)
            if self.note(os.path.isdir(path), path):
                files += find_jsonl(path)
        if not files:
            return
        agg = defaultdict(lambda: [0] * 4)
        responses = 0
        for path in files:
            model, records, events, previous = None, {}, [], None
            for line in read_lines(path):
                if b"token" not in line and b"turn_context" not in line and b"session_meta" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                kind, payload = rec.get("type"), rec.get("payload") or {}
                if not isinstance(payload, dict) or not rec.get("timestamp"):
                    continue
                if kind in ("turn_context", "session_meta") and payload.get("model"):
                    model = payload["model"]
                elif kind == "token_usage_record" and isinstance(payload.get("usage"), dict):
                    records[payload.get("response_id") or rec.get("ordinal")] = (
                        local_day(rec["timestamp"]), model, payload["usage"])
                elif kind == "event_msg" and payload.get("type") == "token_count":
                    last = (payload.get("info") or {}).get("last_token_usage")
                    if isinstance(last, dict) and last != previous:
                        events.append((local_day(rec["timestamp"]), model, last))
                    previous = last if isinstance(last, dict) else previous
            # token_usage_record is exact where present; token_count events are the fallback for older CLIs.
            for day, model_name, usage in (records.values() if records else events):
                bucket = agg[(day, model_name or "unknown")]
                cached = usage.get("cached_input_tokens") or 0
                bucket[0] += (usage.get("input_tokens") or 0) - cached
                bucket[1] += cached
                bucket[2] += usage.get("output_tokens") or 0
                bucket[3] += 1
                responses += 1
        for (day, model), b in sorted(agg.items()):
            self.add(day, "codex", ".codex", model, "transcript",
                     inp=b[0], cache_read=b[1], output=b[2], calls=b[3])
        self.summary["codex_responses"] = responses

    # -- Cline, Roo Code, Kilo Code -----------------------------------------------------------------
    def editor_storage(self):
        if sys.platform == "darwin":
            root = self.path("Library/Application Support")
        elif os.name == "nt":
            root = self.path("AppData", "Roaming")
        else:
            root = self.path(".config")
        for app in VSCODE_FAMILY:
            path = os.path.join(root, app, "User", "globalStorage")
            if os.path.isdir(path):
                yield app, path

    def scan_cline_family(self):
        for app, storage in self.editor_storage():
            for extension, tool in CLINE_EXTENSIONS:
                tasks = os.path.join(storage, extension, "tasks")
                if not self.note(os.path.isdir(tasks), tasks):
                    continue
                agg = defaultdict(lambda: [0] * 5)
                for task in os.listdir(tasks):
                    task_dir = os.path.join(tasks, task)
                    try:
                        with open(os.path.join(task_dir, "ui_messages.json")) as fh:
                            messages = json.load(fh)
                    except (OSError, ValueError):
                        continue
                    model = "unknown"
                    try:
                        with open(os.path.join(task_dir, "task_metadata.json")) as fh:
                            usage = json.load(fh).get("model_usage") or []
                        model = (usage[-1].get("model_id") or model) if usage else model
                    except (OSError, ValueError, AttributeError, IndexError):
                        pass
                    for message in messages if isinstance(messages, list) else []:
                        if message.get("say") != "api_req_started" or not message.get("ts"):
                            continue
                        try:
                            info = json.loads(message.get("text") or "{}")
                        except ValueError:
                            continue
                        tokens_in, tokens_out = info.get("tokensIn") or 0, info.get("tokensOut") or 0
                        writes, reads = info.get("cacheWrites") or 0, info.get("cacheReads") or 0
                        if not (tokens_in or tokens_out or writes or reads):
                            continue  # the entry is written before the response arrives, then updated in place
                        row_model = (message.get("modelInfo") or {}).get("modelId") or model
                        bucket = agg[(local_day(message["ts"]), row_model)]
                        bucket[0] += tokens_in
                        bucket[1] += writes
                        bucket[2] += reads
                        bucket[3] += tokens_out
                        bucket[4] += 1
                for (day, model), b in sorted(agg.items()):
                    self.add(day, tool, f"{app}:{extension}", model, "transcript",
                             inp=b[0], cache_write=b[1], cache_read=b[2], output=b[3], calls=b[4])

    # -- everything else ----------------------------------------------------------------------------
    def scan_goose(self):
        path = self.path(".local/share/goose/sessions/sessions.db")
        if not self.note(os.path.exists(path), path):
            return
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            columns = [r[1] for r in db.execute("pragma table_info(sessions)")]
        except sqlite3.Error:
            return
        time_column = next((c for c in ("updated_at", "created_at") if c in columns), None)
        if not time_column or "accumulated_total_tokens" not in columns:
            return
        agg = defaultdict(lambda: [0] * 4)
        query = (f"select {time_column}, provider_name, model_config_json, accumulated_input_tokens, "
                 "accumulated_output_tokens, accumulated_total_tokens from sessions")
        for ts, provider, config_json, tokens_in, tokens_out, total in db.execute(query):
            if ts is None:
                continue
            model = None
            try:
                model = (json.loads(config_json) or {}).get("model_name")
            except (ValueError, TypeError):
                pass
            bucket = agg[(local_day(ts), model or provider or "unknown")]
            bucket[0] += tokens_in or 0
            bucket[1] += tokens_out or 0
            bucket[2] += total or ((tokens_in or 0) + (tokens_out or 0))
            bucket[3] += 1
        for (day, model), b in sorted(agg.items()):
            self.add(day, "goose", ".goose", model, "transcript",
                     inp=b[0], output=b[1], total=b[2], calls=b[3])

    def scan_aider(self):
        path = self.path(".aider/analytics.jsonl")
        if not self.note(os.path.exists(path), path):
            return
        agg = defaultdict(lambda: [0] * 3)
        for entry in read_jsonl(path):
            if entry.get("event") != "message_send":
                continue
            props = entry.get("properties") or {}
            ts = entry.get("time") or entry.get("timestamp") or props.get("time")
            if ts is None:
                continue
            bucket = agg[(local_day(ts), props.get("main_model") or "unknown")]
            bucket[0] += props.get("prompt_tokens") or 0
            bucket[1] += props.get("completion_tokens") or 0
            bucket[2] += 1
        for (day, model), b in sorted(agg.items()):
            self.add(day, "aider", ".aider", model, "transcript", inp=b[0], output=b[1], calls=b[2])

    def scan_gemini_cli(self):
        files = glob.glob(self.path(".gemini/tmp/*/chats/session-*.json"))
        if not self.note(bool(files), self.path(".gemini/tmp/*/chats")):
            return
        agg = defaultdict(lambda: [0] * 5)
        for path in files:
            try:
                with open(path) as fh:
                    session = json.load(fh)
            except (OSError, ValueError):
                continue
            for message in session.get("messages") or []:
                tokens = message.get("tokens")
                if not tokens or not message.get("timestamp"):
                    continue
                bucket = agg[(local_day(message["timestamp"]), message.get("model") or "unknown")]
                cached = tokens.get("cached", 0)
                bucket[0] += tokens.get("input", 0) - cached
                bucket[1] += cached
                bucket[2] += tokens.get("output", 0) + tokens.get("thoughts", 0)
                bucket[3] += tokens.get("total", 0)
                bucket[4] += 1
        for (day, model), b in sorted(agg.items()):
            self.add(day, "gemini-cli", ".gemini", model, "transcript",
                     inp=b[0], cache_read=b[1], output=b[2], total=b[3], calls=b[4])

    def scan_opencode(self):
        path = self.path(".local/share/opencode/opencode.db")
        if not self.note(os.path.exists(path), path):
            return
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            cursor = db.execute("select time_created, data from message")
        except sqlite3.Error:
            return
        agg = defaultdict(lambda: [0] * 5)
        for created, data in cursor:
            try:
                message = json.loads(data)
            except (ValueError, TypeError):
                continue
            tokens = message.get("tokens")
            if not tokens or created is None:
                continue
            cache = tokens.get("cache") or {}
            bucket = agg[(local_day(created), message.get("modelID") or message.get("model") or "unknown")]
            bucket[0] += tokens.get("input", 0)
            bucket[1] += cache.get("write", 0)
            bucket[2] += cache.get("read", 0)
            bucket[3] += tokens.get("output", 0) + tokens.get("reasoning", 0)
            bucket[4] += 1
        for (day, model), b in sorted(agg.items()):
            self.add(day, "opencode", ".opencode", model, "transcript",
                     inp=b[0], cache_write=b[1], cache_read=b[2], output=b[3], calls=b[4])

    def scan_continue(self):
        files = glob.glob(self.path(".continue/dev_data/*/tokensGenerated.jsonl"))
        if not self.note(bool(files), self.path(".continue/dev_data/*/tokensGenerated.jsonl")):
            return
        agg = defaultdict(lambda: [0] * 3)
        for path in files:
            for entry in read_jsonl(path):
                if not entry.get("timestamp"):
                    continue
                bucket = agg[(local_day(entry["timestamp"]), (entry.get("model") or "unknown").split("/")[-1])]
                bucket[0] += entry.get("promptTokens") or 0
                bucket[1] += entry.get("generatedTokens") or 0
                bucket[2] += 1
        for (day, model), b in sorted(agg.items()):
            self.add(day, "continue", ".continue", model, "transcript", inp=b[0], output=b[1], calls=b[2])

    # -- driver -------------------------------------------------------------------------------------
    def run(self):
        roots = self.claude_roots()
        factors, line_sums = self.scan_claude(roots)
        if self.use_stats_cache:
            self.scan_claude_stats_cache(roots, factors, line_sums)
        for scan in (self.scan_codex, self.scan_cline_family, self.scan_goose, self.scan_aider,
                     self.scan_gemini_cli, self.scan_opencode, self.scan_continue):
            try:
                scan()
            except Exception as exc:  # one broken source must never sink the whole census
                self.summary.setdefault("errors", []).append(f"{scan.__name__}: {exc!r}")
        self.rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
        self.summary.update(self.describe())
        self.summary["unrecorded_windows"] = self.unrecorded_windows(roots)
        return self.rows, self.summary

    def describe(self):
        by = {k: defaultdict(int) for k in ("tool", "config", "kind", "month", "model")}
        coverage = defaultdict(lambda: {"first": None, "last": None, "days": set()})
        for day, tool, config, model, kind, *_rest in self.rows:
            total = _rest[5]
            by["tool"][tool] += total
            by["config"][f"{tool}:{config}"] += total
            by["kind"][kind] += total
            by["month"][day[:7]] += total
            by["model"][model] += total
            span = coverage[f"{tool}:{config}"]
            span["first"] = min(span["first"] or day, day)
            span["last"] = max(span["last"] or day, day)
            span["days"].add(day)
        return {
            "generated": datetime.now().astimezone().isoformat(timespec="seconds"),
            "total_tokens": sum(by["tool"].values()),
            "by": {k: dict(sorted(v.items())) for k, v in by.items()},
            "coverage": {k: {"first": v["first"], "last": v["last"], "days": len(v["days"])}
                         for k, v in sorted(coverage.items())},
            "sources_found": self.found,
            "sources_checked_absent": self.absent,
            "not_covered": [
                "chat products (claude.ai, ChatGPT, Gemini app): run exports.py on a data export",
                "API usage: run usage_api.py with an admin key",
                "editors with no token log (Cursor, Copilot, Windsurf, Antigravity): their own dashboards only",
                "cloud sessions, other machines, and transcripts the tools have already pruned",
            ],
        }


def write_outputs(rows, summary, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    csv_path = os.path.join(out_dir, "census.csv")
    with open(csv_path, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    summary_path = os.path.join(out_dir, "census-summary.json")
    with open(summary_path, "w") as fh:
        json.dump(summary, fh, indent=1)
    return csv_path, summary_path


def format_tokens(value) -> str:
    return f"{value / 1e9:.2f}B" if value >= 5e7 else f"{value / 1e6:.1f}M"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=".", help="directory for census.csv and census-summary.json")
    parser.add_argument("--home", default=None, help="scan this directory as the home directory (default: ~)")
    parser.add_argument("--no-cache", action="store_true",
                        help="ignore Claude Code's stats caches; count only what transcripts still hold")
    parser.add_argument("--default-factor", type=float, default=DEFAULT_DUPLICATION_FACTOR,
                        help="stats-cache duplication factor for models with no transcripts to measure")
    parser.add_argument("--all-models", action="store_true",
                        help="print every model, not just the ten largest")
    args = parser.parse_args(argv)

    scanner = Scanner(home=args.home, use_stats_cache=not args.no_cache, default_factor=args.default_factor)
    rows, summary = scanner.run()
    csv_path, _ = write_outputs(rows, summary, args.out)

    by_tool, by_kind, by_month = summary["by"]["tool"], summary["by"]["kind"], summary["by"]["month"]
    headline = f"total {format_tokens(summary['total_tokens'])} tokens"
    if by_tool:
        headline += "  ·  " + " · ".join(f"{k} {format_tokens(v)}" for k, v in by_tool.items())
    print(headline)
    if by_kind:
        print("by kind: " + " · ".join(f"{k} {format_tokens(v)}" for k, v in by_kind.items()))
    if by_month:
        print("by month: " + " · ".join(f"{k} {format_tokens(v)}" for k, v in sorted(by_month.items())))
    by_model = summary["by"]["model"]
    if by_model:
        ranked = sorted(by_model.items(), key=lambda kv: -kv[1])
        shown = ranked if args.all_models else ranked[:10]
        note = "" if args.all_models else ", top 10; --all-models for every one"
        print(f"\nby model ({len(ranked)} in total{note}):")
        width = max(len(name) for name, _ in shown)
        for name, tokens in shown:
            share = tokens / summary["total_tokens"] if summary["total_tokens"] else 0
            print(f"  {name:<{width}}  {format_tokens(tokens):>8}  {share:5.1%}")
        print()
    print(f"sources found: {len(scanner.found)}; checked and absent: {len(scanner.absent)} "
          "(both listed in census-summary.json)")
    for label, owner in summary["claude_duplicate_config_dirs"].items():
        print(f"  {label} links to the transcripts of {owner}; read once")
    for label, cache in summary.get("claude_stats_caches", {}).items():
        if cache.get("skipped"):
            print(f"  {label} stats cache not used: {cache['skipped']}")
    assumed = summary.get("claude_models_with_assumed_factor")
    if assumed:
        print(f"  no surviving transcripts to measure a duplication factor for {', '.join(assumed)}; "
              f"their cache rows use the default {summary['claude_line_duplication_factor_default']}")
    undated = sum(c.get("undated_lifetime_tokens", 0) for c in summary.get("claude_stats_caches", {}).values())
    if undated:
        print(f"  undated: {format_tokens(undated)} more is in the stats cache's lifetime totals than in its "
              "dated daily series, so it is counted nowhere above")
    for window in summary["unrecorded_windows"][:6]:
        print(f"  no token record: {window['config']} {window['start']}..{window['end']} "
              f"({window['prompts']} prompts on {window['active_days']} days)")
    print(f"wrote {csv_path} and census-summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
