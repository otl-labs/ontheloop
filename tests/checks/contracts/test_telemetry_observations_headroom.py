"""rec-6454: telemetry_observations.yaml keeps room below both contracts-class size caps, with no byte_budgets row."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks.structural._classify import effective_lines

ROOT = Path(__file__).resolve().parents[3]
_REL = "docs/contracts/telemetry_observations.yaml"


def test_observations_contract_has_room_below_both_size_caps() -> None:
    budgets = yaml.safe_load((ROOT / "config/structural_size_budgets.yaml").read_text(encoding="utf-8"))
    row = budgets["classes"]["contracts"]
    assert "telemetry_observations.yaml" not in (budgets.get("byte_budgets", {}).get("contracts") or {})
    text = (ROOT / _REL).read_text(encoding="utf-8")
    assert len((ROOT / _REL).read_bytes()) <= row["max_bytes"] - 4096
    assert effective_lines(text) <= row["limit"] - 20
