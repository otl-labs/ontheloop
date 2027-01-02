"""executor-personas.yaml ships without this repository's personas, lists and owners (rec-7809, T4.40 c32)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts import release_table
from scripts.personas import persona_index
from scripts.release.shipped_contract import NotShippable, shipped_contract, shipped_form

ROOT = Path(__file__).resolve().parents[3]
NAME = "executor-personas.yaml"


def test_the_contract_ships_without_this_repositorys_personas() -> None:
    form = yaml.safe_load(shipped_contract(NAME))
    _, own = persona_index.load_parts(ROOT)
    ours = {row["persona"] for row in own["personas"]}
    assert ours == {"canary_persona", "terraform_plan_reviewer"}
    assert not ours & {row["persona"] for row in form["personas"]}
    table = release_table.load()
    whole = {row["contract"] for row in form["personas"] if table.files[row["contract"]].kind != "split"}
    assert whole == {"docs/contracts/personas/closing_list_reviewer.yaml"}
    assert {table.files[contract].bucket for contract in whole} == {"release_schema_defaults"}
    assert all(table.files[row["contract"]].bucket == "repository_only" for row in own["personas"])


def _capability(doc: dict[str, Any]) -> None:
    doc["capability_vocabulary"]["capabilities"][0]["binding"]["litellm"]["owning_item"] = "later"


@pytest.mark.parametrize(
    ("back", "path"),
    [
        (lambda d: d["fixture_kind"].update(personas=[]), "fixture_kind.personas"),
        (lambda d: d.update(apply_verdict_personas=[]), "apply_verdict_personas"),
        (lambda d: d["personas"][0]["implementation"].update(owning_item="later"), "personas.0.implementation.owning_item"),
        (_capability, "capability_vocabulary.capabilities.0.binding.litellm.owning_item"),
    ],
)
def test_a_moved_block_that_comes_back_has_no_shipped_form(back: Callable[[dict[str, Any]], Any], path: str) -> None:
    doc = yaml.safe_load((ROOT / persona_index.INDEX_REL).read_text(encoding="utf-8"))
    back(doc)
    with pytest.raises(NotShippable, match=rf"own block at {path} "):
        shipped_form(NAME, yaml.safe_dump(doc, sort_keys=False))
