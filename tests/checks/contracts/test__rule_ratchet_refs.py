"""_rule_ratchet over $ref fields: a rule change is matched with the amendment row written in the field's target."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts import _rule_ratchet as ratchet

_REF = "sibling.yaml#/contract/fields/status"
_ROW = {
    "date": "2026-10-15",
    "change_class": "accepted_values_narrow",
    "semantic_break": True,
    "migration_story": "closed retired; census: 0 violators (2026-10-15)",
}


def _materialise(root: Path, values: list[str], log: list[dict[str, Any]], ref: str = _REF) -> Path:
    contracts = root / "docs" / "contracts"
    contracts.mkdir(parents=True)
    table = {"governance": {"table_class": "SCD2"}, "fields": {"status": {"$ref": ref}}}
    target = {
        "fields": {
            "status": {"type": "str", "dq_intent": {"accepted_values": {"values": values}}, "amendment_log": log},
        }
    }
    (contracts / "ops_demo.yaml").write_text(yaml.safe_dump(table), encoding="utf-8")
    (contracts / "sibling.yaml").write_text(yaml.safe_dump(target), encoding="utf-8")
    fs = root / ratchet.field_semantics_rel()
    fs.parent.mkdir(parents=True)
    fs.write_text(yaml.safe_dump({"ops_tables": {"ops_demo": {}}}), encoding="utf-8")
    return root


def _narrowed(tmp_path: Path, log: list[dict[str, Any]]) -> list[str]:
    base = _materialise(tmp_path / "base", ["open", "closed"], [])
    head = _materialise(tmp_path / "head", ["open"], log)
    return ratchet.ratchet_errors(base, head)


def test_narrowing_with_its_row_in_the_ref_target_passes(tmp_path: Path) -> None:
    assert _narrowed(tmp_path, [_ROW]) == []


def test_narrowing_without_a_row_in_the_ref_target_fails(tmp_path: Path) -> None:
    errors = _narrowed(tmp_path, [])

    assert len(errors) == 1
    assert "lost value(s) ['closed']" in errors[0]


@pytest.mark.parametrize("ref", ["absent.yaml#/contract/fields/status", "sibling.yaml#/contract/fields/absent"])
def test_an_unreadable_target_adds_no_rows(tmp_path: Path, ref: str) -> None:
    root = _materialise(tmp_path, ["open"], [_ROW], ref=ref)

    assert ratchet._target_amendments(root / "docs" / "contracts", ref) == []
