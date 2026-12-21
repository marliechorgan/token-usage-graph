"""The one-command report, run the way the README tells a stranger to run it."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_report_runs_from_a_clone_with_nothing_installed(tmp_path):
    # -S skips site-packages, so an installed copy of the package cannot stand in for the clone.
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "PYTHONPATH")}
    result = subprocess.run(
        [sys.executable, "-S", "src/token_usage_graph/report.py",
         "--home", str(tmp_path / "home"), "--out", str(tmp_path / "out"), "--no-chart"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "out" / "census.csv").exists()


def test_an_empty_machine_is_told_so_not_shown_a_usage_error(tmp_path, capsys):
    from token_usage_graph import report

    (tmp_path / "home").mkdir()
    assert report.main(["--home", str(tmp_path / "home"), "--out", str(tmp_path / "out")]) == 0
    shown = capsys.readouterr()
    assert "No usage records found" in shown.out
    assert "usage:" not in shown.out + shown.err


def test_an_output_folder_that_cannot_be_made_is_one_plain_line(tmp_path, capsys):
    import pytest

    from token_usage_graph import report

    (tmp_path / "file").write_text("")
    with pytest.raises(SystemExit):
        report.main(["--out", str(tmp_path / "file" / "out")])
    assert "cannot write to" in capsys.readouterr().err
