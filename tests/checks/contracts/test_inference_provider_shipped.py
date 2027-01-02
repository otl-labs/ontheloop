"""inference-provider.yaml ships without this repository's models, personas and credentials (rec-7810, T4.40 c32)."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.llm import tier_selection
from scripts.release.shipped_contract import NotShippable, shipped_contract, shipped_form

ROOT = Path(__file__).resolve().parents[3]
NAME = "inference-provider.yaml"
SELECTION = "model_id_formats.litellm_persona_selection"


def _own_block_at(path: str) -> str:
    return rf"own block at {re.escape(path)} "


def test_the_contract_ships_without_this_repositorys_models() -> None:
    form = shipped_contract(NAME)
    doc = yaml.safe_load(form)
    assert not tier_selection.holds_choices(doc)
    assert "an edit to the project settings file" in " ".join(doc["tier_model"]["role_model"].split())
    assert "ports.run_persona.litellm.model" in doc["tier_model"]["provider_identity_home"]
    joined, _ = tier_selection.load(ROOT)
    rows = joined["model_id_formats"]["litellm_tier_models"].values()
    ours = [row["default_model"] for row in rows if "default_model" in row]
    assert len(ours) >= 2 and not [model for model in ours if model in form]


@pytest.mark.parametrize(
    ("back", "path"),
    [
        (lambda d: d.update(note="text"), "note"),
        (lambda d: d.update(plan_compliance_checklist=[]), "plan_compliance_checklist"),
        (lambda d: d["tier_model"]["tiers"][0].update(billing_shape="local"), "tier_model.tiers.0.billing_shape"),
        (
            lambda d: d["tier_model"]["tiers"][1].update(cold_start_assertion="not_applicable"),
            "tier_model.tiers.1.cold_start_assertion",
        ),
        (lambda d: d["model_id_formats"].update(litellm_tier_models={}), "model_id_formats.litellm_tier_models"),
        (lambda d: d["model_id_formats"]["litellm_persona_selection"].update(personas=[]), f"{SELECTION}.personas"),
        (lambda d: d["model_id_formats"]["litellm_persona_selection"].update(first_role={}), f"{SELECTION}.first_role"),
    ],
)
def test_a_moved_block_that_comes_back_has_no_shipped_form(back: Callable[[dict[str, Any]], Any], path: str) -> None:
    doc = yaml.safe_load((ROOT / tier_selection._INFERENCE_PROVIDER).read_text(encoding="utf-8"))
    back(doc)
    with pytest.raises(NotShippable, match=_own_block_at(path)):
        shipped_form(NAME, yaml.safe_dump(doc, sort_keys=False))


def test_a_moved_block_case_matches_only_its_own_path() -> None:
    path = f"{SELECTION}.personas"
    assert re.search(_own_block_at(path), f"{NAME}: own block at {path} ships")
    assert not re.search(_own_block_at(path), f"{NAME}: own block at {path.replace('.', '_')} ships")
