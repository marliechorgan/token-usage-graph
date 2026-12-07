#!/usr/bin/env python3
"""Estimate tokens from a chat product's data export, as census rows. Standard library only.

Accepts ``conversations.json`` from a claude.ai export (Settings, Privacy, Export data) or a ChatGPT export
(Settings, Data controls, Export data). The product is detected from the file's shape.

The estimate assumes one token per four characters of text. Human text counts as input and assistant text as
output; because the product re-sends the whole conversation on every turn, everything earlier in a conversation
is counted once per assistant turn as cache read. Attachments, images, tool calls, retrieved documents and the
hidden system prompt are not in an export and are not counted, so the result is a floor. Rows are written with
``kind="export-estimate"`` and drawn tinted on the chart.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from collections import defaultdict
from datetime import datetime, timezone

__all__ = ["CHARS_PER_TOKEN", "chatgpt_messages", "claude_messages", "detect", "estimate", "main"]

COLUMNS = ["day", "tool", "config", "model", "kind",
           "input", "cache_write", "cache_write_1h", "cache_read", "output", "total", "calls"]

#: Characters per token. Four is the long-standing English-text rule of thumb across tokenisers.
CHARS_PER_TOKEN = 4


def to_day(ts):
    if ts is None:
        return None
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, timezone.utc).astimezone().date().isoformat()
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone().date().isoformat()
    except ValueError:
        return str(ts)[:10] or None


def claude_messages(conversation):
    """claude.ai export -> [(day, role, characters, model)] in file order."""
    out = []
    for message in conversation.get("chat_messages") or []:
        text = message.get("text") or "".join(
            block.get("text") or "" for block in (message.get("content") or []) if isinstance(block, dict))
        role = "assistant" if message.get("sender") == "assistant" else "user"
        out.append((to_day(message.get("created_at")), role, len(text), conversation.get("model") or "claude.ai"))
    return out


def chatgpt_messages(conversation):
    """ChatGPT export -> [(day, role, characters, model)] sorted by create time."""
    nodes = []
    for node in (conversation.get("mapping") or {}).values():
        message = (node or {}).get("message") or {}
        role = (message.get("author") or {}).get("role")
        if role not in ("user", "assistant"):
            continue
        parts = (message.get("content") or {}).get("parts") or []
        characters = sum(len(part) for part in parts if isinstance(part, str))
        model = (message.get("metadata") or {}).get("model_slug") or "chatgpt"
        nodes.append((message.get("create_time") or conversation.get("create_time") or 0, role, characters, model))
    nodes.sort(key=lambda node: node[0])
    return [(to_day(ts), role, characters, model) for ts, role, characters, model in nodes]


def detect(conversations):
    """Return (tool name, message extractor) for a parsed export, or raise ValueError."""
    first = conversations[0] if conversations else {}
    if "chat_messages" in first:
        return "claude-ai-chat", claude_messages
    if "mapping" in first:
        return "chatgpt-chat", chatgpt_messages
    raise ValueError("unrecognised export: expected claude.ai conversations (chat_messages) "
                     "or ChatGPT conversations (mapping)")


def estimate(conversations, extract, tool, label):
    """Aggregate an export into census rows plus a coverage dict."""
    agg = defaultdict(lambda: [0] * 4)  # (day, model) -> input chars, re-read chars, output chars, assistant turns
    stats = {"conversations": 0, "messages": 0, "first": None, "last": None}
    for conversation in conversations:
        messages = extract(conversation)
        if not messages:
            continue
        stats["conversations"] += 1
        running = 0
        for day, role, characters, model in messages:
            if day is None:
                continue
            stats["messages"] += 1
            stats["first"] = min(stats["first"] or day, day)
            stats["last"] = max(stats["last"] or day, day)
            entry = agg[(day, model)]
            if role == "assistant":
                entry[2] += characters
                entry[1] += running  # the conversation so far is re-sent with this turn
                entry[3] += 1
            else:
                entry[0] += characters
            running += characters
    rows = []
    for (day, model), entry in sorted(agg.items()):
        inp, cache_read, output = (round(value / CHARS_PER_TOKEN) for value in entry[:3])
        rows.append([day, tool, label, model, "export-estimate",
                     inp, 0, 0, cache_read, output, inp + cache_read + output, entry[3]])
    return rows, stats


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", help="conversations.json from a claude.ai or ChatGPT export")
    parser.add_argument("--out", default=".", help="directory for the census CSV")
    parser.add_argument("--label", default=None, help="config label for the rows, e.g. 'claude.ai personal'")
    args = parser.parse_args(argv)

    with open(args.path) as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        data = data.get("conversations") or list(data.values())
    if not isinstance(data, list):
        parser.error("expected a JSON array of conversations")
    try:
        tool, extract = detect(data)
    except ValueError as exc:
        parser.error(str(exc))

    rows, stats = estimate(data, extract, tool, args.label or os.path.basename(args.path))
    os.makedirs(args.out, exist_ok=True)
    out_path = os.path.join(args.out, f"census-export-{tool}.csv")
    with open(out_path, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    total = sum(row[10] for row in rows)
    print(f"{tool}: {stats['conversations']} conversations, {stats['messages']} messages, "
          f"{stats['first']} .. {stats['last']}; estimated {total / 1e9:.2f}B tokens "
          f"(input {sum(r[5] for r in rows) / 1e6:.0f}M, context re-read {sum(r[8] for r in rows) / 1e6:.0f}M, "
          f"output {sum(r[9] for r in rows) / 1e6:.0f}M)  ·  wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
