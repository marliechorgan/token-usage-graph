"""Sizing a chat export: input, output, and the context the product re-sends on every turn."""

from __future__ import annotations

import csv
import json

import pytest

from token_usage_graph import exports

CLAUDE_EXPORT = [{
    "uuid": "c1",
    "name": "a conversation",
    "created_at": "2026-05-12T12:00:00.000000Z",
    "chat_messages": [
        {"uuid": "m1", "sender": "human", "text": "a" * 400, "created_at": "2026-05-12T12:00:00.000000Z"},
        {"uuid": "m2", "sender": "assistant", "text": "b" * 800, "created_at": "2026-05-12T12:00:30.000000Z"},
        {"uuid": "m3", "sender": "human", "text": "c" * 400, "created_at": "2026-05-12T12:01:00.000000Z"},
        {"uuid": "m4", "sender": "assistant", "content": [{"type": "text", "text": "d" * 400}],
         "created_at": "2026-05-12T12:01:30.000000Z"},
    ],
}]

CHATGPT_EXPORT = [{
    "title": "a conversation",
    "create_time": 1_778_000_000.0,
    "mapping": {
        "root": {"message": None},
        "n1": {"message": {"author": {"role": "user"}, "create_time": 1_778_000_000.0,
                           "content": {"parts": ["x" * 400]}, "metadata": {"model_slug": "gpt-5.2"}}},
        "n2": {"message": {"author": {"role": "assistant"}, "create_time": 1_778_000_060.0,
                           "content": {"parts": ["y" * 800]}, "metadata": {"model_slug": "gpt-5.2"}}},
        "n0": {"message": {"author": {"role": "system"}, "create_time": 1_777_999_999.0,
                           "content": {"parts": ["ignored"]}}},
    },
}]


def test_detects_a_claude_export():
    tool, extract = exports.detect(CLAUDE_EXPORT)
    assert tool == "claude-ai-chat"
    assert [role for _, role, _, _ in extract(CLAUDE_EXPORT[0])] == ["user", "assistant", "user", "assistant"]


def test_detects_a_chatgpt_export_and_orders_by_time():
    tool, extract = exports.detect(CHATGPT_EXPORT)
    assert tool == "chatgpt-chat"
    messages = extract(CHATGPT_EXPORT[0])
    assert [role for _, role, _, _ in messages] == ["user", "assistant"]  # the system turn is not counted
    assert [chars for _, _, chars, _ in messages] == [400, 800]


def test_unknown_shape_is_refused():
    with pytest.raises(ValueError):
        exports.detect([{"something": "else"}])


def test_estimate_counts_input_output_and_re_read_context():
    tool, extract = exports.detect(CLAUDE_EXPORT)
    rows, stats = exports.estimate(CLAUDE_EXPORT, extract, tool, "label")
    assert stats == {"conversations": 1, "messages": 4, "first": "2026-05-12", "last": "2026-05-12"}
    assert len(rows) == 1
    row = rows[0]
    assert row[4] == "export-estimate"
    assert row[5] == 800 // exports.CHARS_PER_TOKEN            # two human turns
    assert row[9] == 1200 // exports.CHARS_PER_TOKEN           # two assistant turns
    # Turn two re-reads 400 characters; turn four re-reads 400 + 800 + 400.
    assert row[8] == (400 + 1600) // exports.CHARS_PER_TOKEN
    assert row[11] == 2                                        # assistant turns
    assert row[10] == row[5] + row[8] + row[9]


def test_estimate_is_a_floor_not_a_measurement():
    """Attachments and hidden prompts are absent from an export, so text alone must undercount."""
    tool, extract = exports.detect(CLAUDE_EXPORT)
    rows, _ = exports.estimate(CLAUDE_EXPORT, extract, tool, "label")
    characters = sum(len(m.get("text", "")) for m in CLAUDE_EXPORT[0]["chat_messages"])
    assert rows[0][5] + rows[0][9] <= characters  # never more than the text can account for


def test_cli_writes_a_census_csv(tmp_path, capsys):
    path = tmp_path / "conversations.json"
    path.write_text(json.dumps(CLAUDE_EXPORT))
    assert exports.main([str(path), "--out", str(tmp_path), "--label", "claude.ai personal"]) == 0
    written = tmp_path / "census-export-claude-ai-chat.csv"
    rows = list(csv.DictReader(written.open()))
    assert rows[0]["tool"] == "claude-ai-chat"
    assert rows[0]["config"] == "claude.ai personal"
    assert "estimated" in capsys.readouterr().out
