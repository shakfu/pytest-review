"""The labelled corpus must stay fully detected, with no false positives."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "measure.py"


@pytest.mark.skipif(not SCRIPT.is_file(), reason="source checkout only")
def test_positive_corpus_fully_detected() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "positives"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "MISSED" not in result.stdout
