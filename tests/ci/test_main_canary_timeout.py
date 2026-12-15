"""main-canary's cancel ceiling matches main-validate's 90 minutes (rec-6002)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _jobs(name: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]


def test_main_canary_timeout_minutes_matches_main_validate() -> None:
    canary = _jobs("main-canary.yml")["canary"]["timeout-minutes"]
    assert canary == 90
    assert canary == _jobs("ci.yml")["main-validate"]["timeout-minutes"]
