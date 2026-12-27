"""scripts/validate.py run as the program without the ontheloop package (rec-6815)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_validate_stops_before_its_own_imports() -> None:
    """-S drops site-packages, so neither the package nor pyyaml is there: the message must come first."""
    result = subprocess.run(
        [sys.executable, "-S", "-m", "scripts.validate", "--pre"],
        cwd=REPO,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "the ontheloop package is not installed" in result.stderr
    assert "Traceback" not in result.stderr
