#!/usr/bin/env python3
"""Is there a model on the vendors' price pages that pricing.py does not know? Exits 1 and names it if so.

    python3 tools/new_models.py            # reads the two public pages
    python3 tools/new_models.py --saved DIR   # reads anthropic.md and openai.md from DIR instead

A new model is reported as unpriced until it is added, which is safe but unhelpful, and nobody notices on their own.
CI runs this once a week. It compares names only: a changed price for a known model still needs a person to look.
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from token_usage_graph import pricing

PAGES = {
    "anthropic": "https://platform.claude.com/docs/en/about-claude/pricing.md",
    "openai": "https://developers.openai.com/api/docs/pricing.md",
}
#: On the pages but left out on purpose: no cached-input price, not a coding model, or limited access.
SKIP = re.compile(r"-(pro|law|healthcare|cyber(-preview)?|search-api|audio|realtime|image|tts|transcribe|preview)\b"
                  r"|^gpt-4|^gpt-(audio|image|live|realtime)|rosalind|^gpt-5(-|$)")


def anthropic_models(page: str) -> set[str]:
    """`| Claude Opus 5.6 |` in a table's first column -> claude-opus-5-6."""
    found = re.findall(r"^\|\s*Claude (Fable|Mythos|Opus|Sonnet|Haiku) (\d+(?:\.\d+)?)\b", page, re.M)
    return {f"claude-{family.lower()}-{version.replace('.', '-')}" for family, version in found}


def openai_models(page: str) -> set[str]:
    """Ids in a table's first or second column, without snapshot dates."""
    found = re.findall(r"^\|[^|\n]*?\b(gpt-\d[\w.-]*)", page, re.M)
    found += re.findall(r"^\|[^|\n]*\|\s*(gpt-\d[\w.-]*)", page, re.M)
    return {re.sub(r"-\d{4}-\d{2}-\d{2}$", "", m) for m in found if not SKIP.search(m)}


def read(name: str, saved: Path | None) -> str:
    if saved:
        return (saved / f"{name}.md").read_text(encoding="utf-8")
    request = urllib.request.Request(PAGES[name], headers={"User-Agent": "token-usage-graph price check"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--saved", type=Path)
    args = parser.parse_args(argv)
    missing = 0
    for name, models_on in (("anthropic", anthropic_models), ("openai", openai_models)):
        listed = models_on(read(name, args.saved))
        if len(listed) < 5:  # the page changed shape: silence here would read as "nothing new"
            print(f"{name}: only {len(listed)} models found on the page, so this check can no longer read it")
            missing += 1
            continue
        unknown = sorted(m for m in listed if pricing.match_model(m, pricing.PRICES) is None)
        names = ": " + ", ".join(unknown) if unknown else ""
        print(f"{name}: {len(listed)} models listed, {len(unknown)} unknown{names}")
        missing += len(unknown)
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
