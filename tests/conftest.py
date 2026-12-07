"""A synthetic home directory with one small, exactly-known log per supported tool.

Every number here is chosen so a test can assert an exact total. Nothing reads the real home directory.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys

import pytest

from token_usage_graph import census

# 12:00 UTC keeps the local calendar date stable in every realistic CI timezone.
DAY = "2026-09-01"
STAMP = f"{DAY}T12:00:00.000Z"
CACHE_DAY = "2026-08-01"
GAP_DAY = "2026-08-20"

#: One Claude Code API call: 10 input, 100 cache write (all 1-hour), 1000 cache read, 50 output.
CLAUDE_CALL_TOKENS = 1160
#: Streaming writes one transcript line per content block; all of them carry the same message-level usage.
CLAUDE_LINES_PER_CALL = 2
CLAUDE_CALLS = 60


@pytest.fixture(autouse=True)
def _no_real_config_dir(monkeypatch):
    """The scanner reads $CLAUDE_CONFIG_DIR whatever home it is given, so unset it for every test."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def claude_record(index):
    return {
        "type": "assistant",
        "timestamp": STAMP,
        "requestId": f"req_{index}",
        "uuid": f"uuid_{index}",
        "message": {
            "id": f"msg_{index}",
            "model": "claude-opus-5",
            "usage": {
                "input_tokens": 10,
                "cache_creation_input_tokens": 100,
                "cache_read_input_tokens": 1000,
                "output_tokens": 50,
                "cache_creation": {"ephemeral_1h_input_tokens": 100, "ephemeral_5m_input_tokens": 0},
            },
        },
    }


@pytest.fixture
def fake_home(tmp_path):
    home = tmp_path / "home"

    # -- Claude Code: 60 calls, each written twice, so the measured duplication factor is exactly 2.0 ----
    write_jsonl(
        home / ".claude/projects/-demo/session.jsonl",
        [claude_record(i) for i in range(CLAUDE_CALLS) for _ in range(CLAUDE_LINES_PER_CALL)],
    )
    # A synthetic turn carries no real usage and must be ignored.
    write_jsonl(
        home / ".claude/projects/-demo/synthetic.jsonl",
        [{"type": "assistant", "timestamp": STAMP, "requestId": "req_x",
          "message": {"id": "msg_x", "model": "<synthetic>", "usage": {"input_tokens": 999999}}}],
    )
    # Stats cache, version 4: the daily series holds input+output only, for a day the transcripts do not cover.
    # visible 200, everything 1000 -> scaled 1000; measured factor 2.0 -> 500 corrected tokens.
    (home / ".claude/stats-cache.json").write_text(json.dumps({
        "version": 4,
        "lastComputedDate": CACHE_DAY,
        "dailyModelTokens": [{"date": CACHE_DAY, "tokensByModel": {"claude-opus-5": 200}}],
        "modelUsage": {"claude-opus-5": {
            "inputTokens": 100, "outputTokens": 100,
            "cacheReadInputTokens": 600, "cacheCreationInputTokens": 200,
        }},
    }))
    # Prompt log: one day with prompts and no surviving token record.
    gap_epoch_ms = int(dt.datetime.fromisoformat(f"{GAP_DAY}T12:00:00").timestamp() * 1000)
    write_jsonl(home / ".claude/history.jsonl",
                [{"timestamp": gap_epoch_ms, "display": "a prompt"} for _ in range(7)])

    # -- a second Claude Code config directory ------------------------------------------------------------
    # Also double-lined: the duplication factor is measured per model across every store at once, so a
    # single-lined call here would blend into the factor and stop it being exactly 2.0.
    write_jsonl(home / ".claude-work/projects/-demo/session.jsonl",
                [claude_record(900) for _ in range(CLAUDE_LINES_PER_CALL)])

    # -- Codex: one exact per-response record, and one older file with token_count events only ------------
    write_jsonl(home / ".codex/sessions/2026/09/01/rollout-a.jsonl", [
        {"timestamp": STAMP, "type": "session_meta", "payload": {"model": "gpt-6"}},
        {"timestamp": STAMP, "type": "token_usage_record", "payload": {
            "response_id": "resp_1",
            "usage": {"input_tokens": 1000, "cached_input_tokens": 900, "output_tokens": 100, "total_tokens": 1100}}},
        # Per-thread running totals double count sub-agents, so they must be ignored.
        {"timestamp": STAMP, "type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": {"total_tokens": 999999},
            "last_token_usage": {"input_tokens": 1000, "cached_input_tokens": 900, "output_tokens": 100}}}},
    ])
    write_jsonl(home / ".codex/archived_sessions/rollout-b.jsonl", [
        {"timestamp": STAMP, "type": "turn_context", "payload": {"model": "gpt-5.6"}},
        {"timestamp": STAMP, "type": "event_msg", "payload": {"type": "token_count", "info": {
            "last_token_usage": {"input_tokens": 200, "cached_input_tokens": 0, "output_tokens": 20}}}},
        # An identical consecutive event is the same response reported twice.
        {"timestamp": STAMP, "type": "event_msg", "payload": {"type": "token_count", "info": {
            "last_token_usage": {"input_tokens": 200, "cached_input_tokens": 0, "output_tokens": 20}}}},
        {"timestamp": STAMP, "type": "event_msg", "payload": {"type": "token_count", "info": {
            "last_token_usage": {"input_tokens": 300, "cached_input_tokens": 100, "output_tokens": 30}}}},
    ])

    # -- Cline, under both the macOS and the Linux editor-storage roots so the suite is portable ---------
    cline_ts = int(dt.datetime.fromisoformat(f"{DAY}T12:00:00").timestamp() * 1000)
    cline_messages = [
        {"ts": cline_ts, "say": "api_req_started", "text": json.dumps({"request": "..."})},  # written before the reply
        {"ts": cline_ts, "say": "api_req_started", "modelInfo": {"modelId": "claude-opus-5"},
         "text": json.dumps({"tokensIn": 40, "tokensOut": 60, "cacheWrites": 100, "cacheReads": 800, "cost": 0.01})},
        {"ts": cline_ts, "say": "text", "text": "not an api request"},
    ]
    for root in ("Library/Application Support", ".config"):
        task = home / root / "Code/User/globalStorage/saoudrizwan.claude-dev/tasks/1700000000000"
        task.mkdir(parents=True, exist_ok=True)
        (task / "ui_messages.json").write_text(json.dumps(cline_messages))
        (task / "task_metadata.json").write_text(json.dumps({"model_usage": [{"model_id": "claude-opus-5"}]}))

    # -- Goose ------------------------------------------------------------------------------------------
    goose_db = home / ".local/share/goose/sessions/sessions.db"
    goose_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(goose_db) as db:
        db.execute("create table sessions (id text, updated_at text, provider_name text, model_config_json text, "
                   "accumulated_input_tokens int, accumulated_output_tokens int, accumulated_total_tokens int)")
        db.execute("insert into sessions values (?,?,?,?,?,?,?)",
                   ("s1", STAMP, "anthropic", json.dumps({"model_name": "claude-sonnet-5"}), 500, 100, 600))

    # -- Aider ------------------------------------------------------------------------------------------
    write_jsonl(home / ".aider/analytics.jsonl", [
        {"event": "message_send", "time": f"{DAY}T12:00:00Z",
         "properties": {"main_model": "claude-opus-5", "prompt_tokens": 300, "completion_tokens": 40}},
        {"event": "command", "time": f"{DAY}T12:00:00Z", "properties": {}},
    ])

    # -- Gemini CLI -------------------------------------------------------------------------------------
    gemini = home / ".gemini/tmp/demo/chats/session-2026-09-01-aaaa.json"
    gemini.parent.mkdir(parents=True, exist_ok=True)
    gemini.write_text(json.dumps({"messages": [
        {"timestamp": STAMP, "type": "gemini", "model": "gemini-3-flash",
         "tokens": {"input": 500, "output": 20, "cached": 100, "thoughts": 30, "total": 550}},
        {"timestamp": STAMP, "type": "user"},
    ]}))

    # -- OpenCode ---------------------------------------------------------------------------------------
    opencode_db = home / ".local/share/opencode/opencode.db"
    opencode_db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(opencode_db) as db:
        db.execute("create table message (id text, time_created int, data text)")
        db.execute("insert into message values (?,?,?)", ("m1", int(cline_ts), json.dumps(
            {"modelID": "gemma-4", "tokens": {"input": 200, "output": 30, "reasoning": 5,
                                              "cache": {"read": 40, "write": 10}}})))

    # -- Continue ---------------------------------------------------------------------------------------
    write_jsonl(home / ".continue/dev_data/0.2.0/tokensGenerated.jsonl", [
        {"timestamp": STAMP, "model": "vendor/profile/anthropic/claude-3-7-sonnet-latest",
         "promptTokens": 100, "generatedTokens": 10},
    ])
    return home


@pytest.fixture
def scan(fake_home):
    """Run a full scan of the synthetic home and return (rows, summary, rows-by-tool)."""
    scanner = census.Scanner(home=str(fake_home))
    rows, summary = scanner.run()
    by_tool = {}
    for row in rows:
        by_tool.setdefault(row[1], []).append(row)
    return rows, summary, by_tool


@pytest.fixture
def editor_root():
    """The editor-storage directory name this platform actually scans."""
    return "Library/Application Support" if sys.platform == "darwin" else ".config"
