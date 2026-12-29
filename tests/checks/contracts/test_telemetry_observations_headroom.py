"""rec-6454: telemetry_observations.yaml keeps room below both contracts-class size caps, with no byte_budgets row."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks.structural._classify import compose, effective_lines
from scripts.paths import role

ROOT = Path(__file__).resolve().parents[3]
_REL = "docs/contracts/telemetry_observations.yaml"


def test_observations_contract_has_room_below_both_size_caps() -> None:
    classes = yaml.safe_load(role("structural_size_classes").read_text(encoding="utf-8"))
    budgets = compose(classes, yaml.safe_load(role("structural_size_budgets").read_text(encoding="utf-8")))
    row = next(c for c in budgets["classes"] if c["slug"] == "contracts")
    assert "telemetry_observations.yaml" not in budgets["byte_budgets"]
    text = (ROOT / _REL).read_text(encoding="utf-8")
    assert len((ROOT / _REL).read_bytes()) <= row["max_bytes"] - 4096
    assert effective_lines(text) <= row["limit"] - 20
