#!/usr/bin/env python3
"""What the counted tokens would have cost at published list prices, by month and by model, and how sure that is.

Reads the census CSVs. Every row is priced at the rate in force on its own day (see pricing.py). Rows that are estimates
(history repaired from the stats cache, chat exports sized from text) are added up separately, so a total that rests on
them says so. Tokens of a model with no published price are counted, never valued.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date

from token_usage_graph import pricing

__all__ = ["COUNTED_KINDS", "cost_summary", "print_costs"]

#: Row kinds that are a real count rather than an estimate.
COUNTED_KINDS = {"transcript", "api-report"}


def cost_summary(paths) -> dict:
    months, models = defaultdict(float), defaultdict(float)
    total = estimated = 0.0
    unpriced, sources = defaultdict(int), set()
    for path in paths:
        with open(path, newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                day = date.fromisoformat(row["day"])
                price = pricing.price_for(row["model"], day)
                if price is None:
                    unpriced[row["model"] or "unknown"] += int(row["total"])
                    continue
                usd = pricing.price_row(row["model"], day, *(int(row[k]) for k in (
                    "input", "cache_write", "cache_write_1h", "cache_read", "output")))
                months[row["day"][:7]] += usd
                models[pricing.match_model(row["model"], pricing.PRICES)] += usd
                sources.add(price.source)
                total += usd
                if row["kind"] not in COUNTED_KINDS:
                    estimated += usd
    return {
        "what": "US dollars at API list prices on the day of use; a subscription is not billed at these rates",
        "total": round(total, 2),
        "of_which_estimated": round(estimated, 2),
        "by_month": {m: round(v, 2) for m, v in sorted(months.items())},
        "by_model": {m: round(v, 2) for m, v in sorted(models.items(), key=lambda kv: -kv[1])},
        "tokens_with_no_published_price": dict(sorted(unpriced.items(), key=lambda kv: -kv[1])),
        "price_sources": sorted(sources),
    }


def print_costs(costs) -> None:
    share = costs["of_which_estimated"] / costs["total"] if costs["total"] else 0
    print(f"\nat API list prices: ${costs['total']:,.0f}"
          + (f", of which ${costs['of_which_estimated']:,.0f} ({share:.0%}) rests on estimated rows" if share else ""))
    print("cost by month: " + " · ".join(f"{m} ${v:,.0f}" for m, v in costs["by_month"].items()))
    print("cost by model: " + " · ".join(f"{m} ${v:,.0f}" for m, v in list(costs["by_model"].items())[:6]))
    if costs["tokens_with_no_published_price"]:
        print("no published price, so not in the total: " + ", ".join(costs["tokens_with_no_published_price"]))
