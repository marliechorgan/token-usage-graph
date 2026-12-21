#!/usr/bin/env python3
"""Dated list prices per model, and the rules for applying them.

Why dated. A model's price is not always fixed for the life of the model. Anthropic has kept per-model prices
stable since launch, so for Claude the model id is already a proxy for time — Opus 4.6 tokens could only have
been spent while Opus 4.6 existed. OpenAI has not: GPT-5.6 Terra and Luna were cut permanently on 2026-07-30
and GPT-5.6 Sol promotionally from 2026-08-21. Valuing a July token at a September price is simply wrong, so
every entry carries the date it took effect and the census picks the entry in force on the day of the usage.

Why a model may be unpriced. A model with no entry here is reported as unpriced rather than valued at a
neighbour's rate. A missing number is a question someone will chase; a substituted one is an answer nobody
re-opens. `unpriced_models()` exists so the caller can say what it could not value.

Every figure below is a published list price for the first-party API. Subscriptions are not billed at these
rates, and negotiated, batch, priority, fast-mode, long-context and data-residency rates all differ.
"""

from __future__ import annotations

import re
from collections import namedtuple
from datetime import date

__all__ = ["ANTHROPIC_SOURCE", "OPENAI_SOURCE", "Price", "match_model", "price_for", "price_row", "unpriced_models"]

ANTHROPIC_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-21)"
OPENAI_SOURCE = "https://developers.openai.com/api/docs/pricing (checked 2026-12-15)"
OPENAI_CODEX_52_SOURCE = "https://developers.openai.com/api/docs/models/gpt-5.2-codex (checked 2026-12-21)"

#: USD per million tokens. ``cache_write_5m`` / ``cache_write_1h`` default to the vendor multiplier when None:
#: 1.25x input for a 5-minute write, 2x input for a 1-hour write. ``since`` is the day the price took effect.
Price = namedtuple("Price", "input output cache_read cache_write_5m cache_write_1h since source")


def _p(inp, out, cache_read, *, write_5m=None, write_1h=None, since=None, source=""):
    return Price(inp, out, cache_read, write_5m, write_1h, since, source)


#: Keyed by model id. `match_model` lets a snapshot of the same model (``claude-haiku-4-5-20251001``) use its key,
#: and nothing else: a newer model whose id merely starts with a key has no price until it is added here.
#: Each value is a list of prices oldest-first; the entry in force on the day of use is the one applied.
PRICES = {
    # -- Anthropic. Stable since launch; cache reads are 0.1x input except where stated. ------------------
    "claude-fable-5-2": [_p(8, 40, 0.20, source=ANTHROPIC_SOURCE)],  # cache read 0.025x, not 0.1x
    "claude-mythos-5-2": [_p(8, 40, 0.20, source=ANTHROPIC_SOURCE)],
    "claude-fable-5-1": [_p(10, 50, 0.25, source=ANTHROPIC_SOURCE)],  # cache read 0.025x, not 0.1x
    "claude-fable-5": [_p(10, 50, 1.0, source=ANTHROPIC_SOURCE)],
    "claude-mythos-5-1": [_p(10, 50, 0.25, source=ANTHROPIC_SOURCE)],
    "claude-mythos-5": [_p(10, 50, 1.0, source=ANTHROPIC_SOURCE)],
    "claude-opus-5-6": [_p(4, 20, 0.20, source=ANTHROPIC_SOURCE)],  # cache read 0.05x
    "claude-opus-5-5": [_p(4, 20, 0.20, source=ANTHROPIC_SOURCE)],
    "claude-opus-5": [_p(5, 25, 0.50, source=ANTHROPIC_SOURCE)],
    "claude-opus-4-8": [_p(5, 25, 0.50, source=ANTHROPIC_SOURCE)],
    "claude-opus-4-7": [_p(5, 25, 0.50, source=ANTHROPIC_SOURCE)],
    "claude-opus-4-6": [_p(5, 25, 0.50, source=ANTHROPIC_SOURCE)],
    "claude-opus-4-5": [_p(5, 25, 0.50, source=ANTHROPIC_SOURCE)],
    "claude-opus-4-1": [_p(15, 75, 1.50, source=ANTHROPIC_SOURCE)],
    "claude-opus-4": [_p(15, 75, 1.50, source=ANTHROPIC_SOURCE)],
    # Sonnet 5 launched at $2/$10 as introductory pricing; a rise to $3/$15 on 2026-09-01 was announced and
    # then cancelled, so there is one price for the model's whole life.
    "claude-sonnet-5-6": [_p(2, 10, 0.10, source=ANTHROPIC_SOURCE)],
    "claude-sonnet-5-5": [_p(2, 10, 0.10, source=ANTHROPIC_SOURCE)],
    "claude-sonnet-5": [_p(2, 10, 0.20, source=ANTHROPIC_SOURCE)],
    "claude-sonnet-4-6": [_p(3, 15, 0.30, source=ANTHROPIC_SOURCE)],
    "claude-sonnet-4-5": [_p(3, 15, 0.30, source=ANTHROPIC_SOURCE)],
    "claude-sonnet-4": [_p(3, 15, 0.30, source=ANTHROPIC_SOURCE)],
    # Haiku 5.5 costs 5x above 100,000 prompt tokens. A daily row cannot see prompt size, so this is the lower rate.
    "claude-haiku-5-5": [_p(0.10, 0.50, 0.01, source=ANTHROPIC_SOURCE)],
    "claude-haiku-4-5": [_p(1, 5, 0.10, source=ANTHROPIC_SOURCE)],
    "claude-3-5-haiku": [_p(0.80, 4, 0.08, source=ANTHROPIC_SOURCE)],  # retired 2026-02-19
    "claude-3-7-sonnet": [_p(3, 15, 0.30, source=ANTHROPIC_SOURCE)],  # retired 2026-02-19
    # -- OpenAI. Cache writes are 1.25x input on GPT-5.6 and later; there is no 1-hour tier. ---------------
    # These are the rates for prompts up to 272,000 tokens; longer ones cost more. A daily row cannot see prompt size.
    "gpt-6.3-astra": [_p(8, 40, 0.40, source=OPENAI_SOURCE)],
    "gpt-6.2-astra": [_p(8, 40, 0.40, source=OPENAI_SOURCE)],
    "gpt-6.2-sol": [_p(2, 10, 0.10, source=OPENAI_SOURCE)],
    "gpt-6.1-sol": [_p(2, 10, 0.10, source=OPENAI_SOURCE)],
    "gpt-6.1-terra": [_p(1, 5, 0.05, source=OPENAI_SOURCE)],
    "gpt-6-sol": [_p(2, 10, 0.20, source=OPENAI_SOURCE)],
    "gpt-6-luna": [_p(0.10, 0.50, 0.01, source=OPENAI_SOURCE)],
    "gpt-6-astra": [_p(10, 50, 1.00, write_1h=12.50, source=OPENAI_SOURCE)],
    "gpt-5.6-sol": [
        _p(5, 30, 0.50, source=OPENAI_SOURCE),
        _p(4, 20, 0.40, since=date(2026, 8, 21), source=OPENAI_SOURCE + " — promotional, at least to 2026-11-21"),
        # The launch price was listed again on 2026-12-15. The exact day it came back was not published, so this
        # uses the day after the promotion's last announced day.
        _p(5, 30, 0.50, since=date(2026, 11, 22), source=OPENAI_SOURCE),
    ],
    "gpt-5.6-terra": [
        _p(2.50, 15, 0.25, source=OPENAI_SOURCE),
        _p(2, 12, 0.20, since=date(2026, 7, 30), source=OPENAI_SOURCE + " — permanent reduction"),
    ],
    "gpt-5.6-luna": [
        _p(1, 6, 0.10, source=OPENAI_SOURCE),
        _p(0.20, 1.20, 0.02, since=date(2026, 7, 30), source=OPENAI_SOURCE + " — permanent reduction"),
    ],
    "gpt-5.6-cyber": [_p(12.50, 75, 1.25, source=OPENAI_SOURCE)],
    "gpt-5.5": [_p(5, 30, 0.50, source=OPENAI_SOURCE)],
    "gpt-5.4": [_p(2.50, 15, 0.25, source=OPENAI_SOURCE)],
    "gpt-5.4-mini": [_p(0.75, 4.50, 0.075, source=OPENAI_SOURCE)],
    "gpt-5.4-nano": [_p(0.20, 1.25, 0.02, source=OPENAI_SOURCE)],
    "gpt-5.3-codex": [_p(1.75, 14, 0.175, source=OPENAI_SOURCE)],
    "gpt-5.2-codex": [_p(1.75, 14, 0.175, source=OPENAI_CODEX_52_SOURCE)],
    "gpt-5.2": [_p(1.75, 14, 0.175, source=OPENAI_SOURCE)],
    "gpt-5.1": [_p(1.25, 10, 0.125, source=OPENAI_SOURCE)],
}

#: Models seen in real logs that deliberately have no price: internal or undocumented, so they stay unpriced.
KNOWN_UNPRICED = {
    "codex-auto-review": "an internal Codex review pass; no published per-token rate",
    "unknown": "the log did not record which model served the call",
}

_seen_unpriced: dict[str, int] = {}

#: What may follow a model id and still be the same model: a snapshot date, ``-latest``, a Bedrock or Vertex
#: version, or Claude Code's ``[1m]`` context marker.
_SAME_MODEL = re.compile(r"(-latest|[-@]\d{8}|-\d{4}-\d{2}-\d{2})?(-v\d+(:\d+)?)?(\[1m\])?", re.ASCII)


def match_model(model, table):
    """The key in ``table`` naming this exact model, or None.

    A plain prefix is not enough: ``claude-opus-5-6`` starts with ``claude-opus-5`` and is a different model at a
    different price.
    """
    return next((k for k in table if model.startswith(k) and _SAME_MODEL.fullmatch(model[len(k):])), None)


def price_for(model, day=None):
    """The Price in force for a model on a given day, or None when the model has no published rate."""
    if not model:
        return None
    key = match_model(model, PRICES)
    if key is None:
        return None
    entries = PRICES[key]
    applicable = [e for e in entries if e.since is None or (day is not None and day >= e.since)]
    # Before the first dated entry, the launch price (the one with no `since`) applies.
    return max(applicable, key=lambda e: e.since or date.min) if applicable else entries[0]


def price_row(model, day, inp, cache_write, cache_write_1h, cache_read, output):
    """USD for one census row at the list price in force that day. Returns 0.0 for an unpriced model."""
    rates = price_for(model, day)
    if rates is None:
        _seen_unpriced[model or "unknown"] = _seen_unpriced.get(model or "unknown", 0) + int(
            inp + cache_write + cache_read + output)
        return 0.0
    write_1h_rate = rates.cache_write_1h if rates.cache_write_1h is not None else rates.input * 2
    write_5m_rate = rates.cache_write_5m if rates.cache_write_5m is not None else rates.input * 1.25
    write_5m = max(cache_write - cache_write_1h, 0)
    return (inp * rates.input + output * rates.output + cache_read * rates.cache_read
            + cache_write_1h * write_1h_rate + write_5m * write_5m_rate) / 1e6


def unpriced_models():
    """{model: tokens} for every model that could not be valued since the last reset, largest first."""
    return dict(sorted(_seen_unpriced.items(), key=lambda kv: -kv[1]))


def reset_unpriced():
    _seen_unpriced.clear()
