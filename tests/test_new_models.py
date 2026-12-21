"""The weekly check for models the price table does not know, shown pages it must pass and pages it must fail."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import new_models

ANTHROPIC = "".join(f"| Claude {m} | $1 / MTok |\n" for m in ("Opus 5.6", "Sonnet 5.6", "Haiku 5.5", "Fable 5.2", "Opus 4.8"))
OPENAI = "".join(f"| {m} | $1.00 |\n" for m in ("gpt-6.3-astra", "gpt-6.2-sol", "gpt-6-luna", "gpt-5.6-sol", "gpt-5.4-mini",
                                                "gpt-5.5-pro"))


def run(tmp_path, anthropic=ANTHROPIC, openai=OPENAI):
    (tmp_path / "anthropic.md").write_text(anthropic)
    (tmp_path / "openai.md").write_text(openai)
    return new_models.main(["--saved", str(tmp_path)])


def test_known_models_pass(tmp_path):
    assert run(tmp_path) == 0


def test_a_new_model_from_either_vendor_fails_and_is_named(tmp_path, capsys):
    assert run(tmp_path, anthropic=ANTHROPIC + "| Claude Opus 5.7 | $4 / MTok |\n") == 1
    assert "claude-opus-5-7" in capsys.readouterr().out
    assert run(tmp_path, openai=OPENAI + "| gpt-6.4-astra | $8.00 |\n") == 1
    assert "gpt-6.4-astra" in capsys.readouterr().out


def test_a_page_it_can_no_longer_read_fails_instead_of_saying_nothing_new(tmp_path):
    assert run(tmp_path, openai="<html>moved</html>") == 1
