"""rec-7613: T4.21's fourth criterion names whose pull request passes the boundary check."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.roadmap.roadmap_archive import hydrate_from_disk

_ROADMAP = Path(__file__).resolve().parents[2] / "docs/ROADMAP-PLATFORM.yaml"
_TEXT = "A PR the operator opens from this repository that touches a boundary path passes (no extra step for the operator)"


def _criterion(item_id: str, crit_id: str) -> str:
    doc = hydrate_from_disk(yaml.safe_load(_ROADMAP.read_text(encoding="utf-8")), _ROADMAP)
    item = next(entry for entry in doc["tier_items"] if entry["id"] == item_id)
    crit = next(entry for entry in item["exit_criteria"] if entry["id"] == crit_id)
    return " ".join(str(crit["text"]).split())


def test_c4_names_whose_pull_request_passes():
    assert _criterion("T4.21", "c4") == _TEXT
