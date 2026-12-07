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
