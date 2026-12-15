"""T4.40 config-layout criteria c40-c51 (rec-6108): each cites its rec; T4.24 c3 names the pinned requirement set."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[2]


def _item(item_id: str) -> dict:
    items = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))["tier_items"]
    return next(i for i in items if i["id"] == item_id)


def test_t4_40_config_layout_criteria() -> None:
    criteria = {c["id"]: c for c in _item("T4.40")["exit_criteria"]}
    assert criteria["c40"]["status"] == "met" and criteria["c40"]["met_by"] == "config-layout-direction"
    assert "rec-6108" in criteria["c40"]["text"]
    for n in range(41, 52):
        crit = criteria[f"c{n}"]
        assert f"rec-{6109 + n - 41}" in crit["text"], n
        assert crit["status"] == "open" or crit.get("met_by"), n


def test_t4_24_c3_names_pinned_requirement_set() -> None:
    c3 = next(c for c in _item("T4.24")["exit_criteria"] if c["id"] == "c3")
    assert "config/engine_pin.yaml" not in c3["text"] and "pinned requirement set" in c3["text"]
