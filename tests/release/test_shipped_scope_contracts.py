"""The scope boundary and the decision compaction rules ship, and the checks that ship read them (rec-7290)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.checks.decisions import consolidation
from scripts.checks.verification import directory_moves, validate_scope_boundary
from scripts.paths import CONTRACTS_REL, contract, current
from scripts.personas import review_input, route
from scripts.release import shipped_contract as sc

SCOPE = "implement-scope-boundary.yaml"
COMPACTION = "decision-compaction.yaml"


def _source(name: str) -> dict[str, Any]:
    return yaml.safe_load(contract(name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def shipped() -> dict[str, Any]:
    return {name: yaml.safe_load(sc.shipped_contract(name)) for name in (SCOPE, COMPACTION)}


def _owners(doc: dict[str, Any]) -> list[str]:
    return [row["residual_owner"] for row in doc["invariants"]["content"]["enforcement_coverage"] if "residual_owner" in row]


def _owners_are_upstream(source: dict[str, Any], form: dict[str, Any]) -> bool:
    return _owners(form) == ["the upstream repository"] * len(_owners(source)) != []


def test_the_parts_that_are_ours_alone_are_out_of_the_shipped_scope_boundary(shipped: dict[str, Any]) -> None:
    source, form = _source(SCOPE), shipped[SCOPE]
    ours = "roadmap_liveness_baseline_shrink"
    assert source["invariants"]["content"].keys() - form["invariants"]["content"].keys() == {"earned_autonomy"}
    assert source["sanction_rows"].keys() - form["sanction_rows"].keys() == {ours}
    assert source["unmodelled_companions"] and form["unmodelled_companions"] == []
    assert _owners_are_upstream(source, form)
    text = yaml.safe_dump(form, width=10_000)
    assert "earned_autonomy" not in text and ours not in text


def test_the_owner_pin_holds_with_a_second_enforcement_row() -> None:
    source = _source(SCOPE)
    source["invariants"]["content"]["enforcement_coverage"].append({"residual_owner": "a second owner"})
    form = yaml.safe_load(sc.shipped_form(SCOPE, yaml.safe_dump(source, sort_keys=False)))
    assert _owners_are_upstream(source, form)
    for wrong in (["the upstream repository"], ["the upstream repository", "a second owner"], []):
        rows = [{"residual_owner": owner} for owner in wrong]
        assert not _owners_are_upstream(source, {"invariants": {"content": {"enforcement_coverage": rows}}})


def test_every_declared_part_is_still_in_its_contract() -> None:
    for name, parts in sc.OWN_PARTS.items():
        data = _source(name)
        for spec, part in parts.items():
            held = [holder[key] for holder, key, _path in sc._sites(data, tuple(spec.split(".")))]
            assert held and part not in held, (name, spec)


def test_the_checks_read_the_same_rules_from_the_shipped_scope_boundary(shipped: dict[str, Any], tmp_path: Any) -> None:
    source, form = _source(SCOPE), shipped[SCOPE]
    capabilities = {"boundary_patterns": ["x"]}
    assert directory_moves.load_rule(form, capabilities) == directory_moves.load_rule(source, capabilities) is not None
    path = tmp_path / CONTRACTS_REL / SCOPE
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(form, sort_keys=False), encoding="utf-8")
    assert route.permitted_fields(tmp_path) == route.permitted_fields(current().project_root)
    read = yaml.safe_load(review_input._dispositions(tmp_path))
    assert read.keys() == source["invariants"]["content"]["review_dispositions"].keys() and all(read.values())


def test_every_sanction_row_that_ships_is_one_the_check_acts_on(shipped: dict[str, Any]) -> None:
    doc, root = SimpleNamespace(verification_plan=[], scope=[]), current().project_root
    for name, row in shipped[SCOPE]["sanction_rows"].items():
        failed: list[str] = []
        kind = row["trigger"]["kind"]
        paths = validate_scope_boundary._row_derived_paths(kind, row, doc, "plan.yaml", set(), root, "HEAD", failed, {})
        assert paths is not None and failed == [], name


def test_the_shipped_compaction_rules_keep_every_value_a_check_reads(shipped: dict[str, Any], tmp_path: Any) -> None:
    path = tmp_path / consolidation.CONTRACT
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(shipped[COMPACTION], sort_keys=False), encoding="utf-8")
    threshold = consolidation.load_threshold(current().project_root)
    assert threshold is not None and consolidation.load_threshold(tmp_path) == threshold
    source = _source(COMPACTION)["consolidation"]["manifest"]
    assert shipped[COMPACTION]["consolidation"]["manifest"].keys() == source.keys()
