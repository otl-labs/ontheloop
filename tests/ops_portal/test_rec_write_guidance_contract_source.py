"""Rec write guidance reads the ops_recommendations field prose from its Class A contract (rec-6319, rec-4396)."""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from scripts.contracts import load_contract, resolve_refs
from scripts.ops_portal.rec_write_guidance import get_rec_write_guidance

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = REPO / "docs" / "contracts"
PROSE_KEYS = ("description", "semantics", "populated_by", "write_time_validation", "governance_notes")


def test_rec_columns_come_from_the_contract() -> None:
    resolved = resolve_refs(load_contract(CONTRACTS / "ops_recommendations.yaml"), CONTRACTS)
    guidance = get_rec_write_guidance()
    assert resolved
    for name, spec in resolved.items():
        dumped = spec.model_dump(exclude_none=True)
        assert name in guidance, name
        for key in PROSE_KEYS:
            if dumped.get(key):
                assert guidance[name].get(key) == dumped[key], (name, key)


def test_guidance_follows_the_contract_path(tmp_path: Path) -> None:
    for name in ("ops_recommendations.yaml", "source-lineage.yaml"):
        shutil.copy(CONTRACTS / name, tmp_path / name)
    target = tmp_path / "ops_recommendations.yaml"
    text = target.read_text(encoding="utf-8")
    assert "The command proves the rec's condition" in text
    target.write_text(text.replace("The command proves the rec's condition", "FIXTURE-SENTINEL proves the rec's condition"))
    guidance = get_rec_write_guidance(contract_path=target)
    assert "FIXTURE-SENTINEL" in guidance["acceptance"]["semantics"]
    assert "FIXTURE-SENTINEL" not in get_rec_write_guidance()["acceptance"]["semantics"]


def test_ops_yaml_holds_no_rec_column_prose() -> None:
    data = yaml.safe_load((REPO / "config/agent/data_quality/ops.yaml").read_text(encoding="utf-8"))
    columns = data["tables"]["ops_recommendations"]["columns"]
    assert columns
    for name, col in columns.items():
        assert not (col or {}).get("description"), name
        assert not (col or {}).get("semantics"), name


def test_other_tables_still_project_ops_yaml() -> None:
    data = yaml.safe_load((REPO / "config/agent/data_quality/ops.yaml").read_text(encoding="utf-8"))
    guidance = get_rec_write_guidance()
    for table, col in (("ops_decisions", "decision_id"), ("ops_execution_plans", "rec_id")):
        col_def = (data["tables"].get(table) or {}).get("columns", {}).get(col)
        if col_def is None:
            continue
        assert guidance[col]["description"] == col_def.get("description", "")
        assert guidance[col]["semantics"] == col_def.get("semantics", "")
    contract_id = yaml.safe_load((CONTRACTS / "ops_recommendations.yaml").read_text(encoding="utf-8"))["fields"]["id"]
    assert guidance["id"]["description"] == contract_id["description"].strip()


def test_source_guidance_names_the_explicit_rule() -> None:
    guidance = get_rec_write_guidance()
    populated = guidance["source"]["populated_by"]
    assert "refuses a write without one" in populated
    assert "no default" in populated
    assert "AGENT_TYPE variable" in populated
    for entry in guidance.values():
        for value in entry.values():
            if isinstance(value, str):
                assert "Never set by agents" not in value


def test_acceptance_guidance_recommends_no_refused_shape() -> None:
    semantics = get_rec_write_guidance()["acceptance"]["semantics"]
    assert "::node_id" in semantics
    assert "acceptance_probes" in semantics
    for banned in ("assert a negation", "negation flag", "count assertion", "not-yet-created", "step_runner"):
        assert banned not in semantics, banned


def test_planning_skill_points_field_prose_at_the_contract() -> None:
    text = (REPO / ".claude/skills/planning/SKILL.md").read_text(encoding="utf-8")
    start = text.index("- Field documentation:")
    bullet = text[start : text.index("\n- ", start + 1)]
    assert "docs/contracts" in bullet
    assert "column entry in ops.yaml" not in bullet
