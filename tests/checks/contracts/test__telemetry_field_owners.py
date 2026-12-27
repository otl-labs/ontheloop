"""Mirror tests for the reader of ontheloop/telemetry/field_owners.yaml: shapes refused, the join, and the live file.

The file's name above also makes the fast tier run this module when only that file changes."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts import _telemetry_field_owners as field_owners
from scripts.checks.contracts.validate_telemetry_field_realization import canonical_tables, load_contracts, owner_recs
from scripts.paths import contract_rel, role_rel

ROOT = Path(__file__).resolve().parents[3]
_BLOCK = {"produced": {"write_boundary": ["e"]}, "unproduced": ["u", "g"], "retired": ["x"]}


def _write(root: Path, text: str) -> Path:
    path = root / role_rel(field_owners.ROLE)
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize(
    "text",
    [
        "",
        "owners: {}",
        "owners: [a]",
        "other: {t: {a: rec-1}}",
        "owners: {t: {a: rec-1}}\nmore: 1",
        "owners: {t: }",
        "owners: {t: [a]}",
        "owners: {t: {a: 1}}",
        "owners: {t: {a: }}",
        "owners: {t: {a: rec-1}",
    ],
)
def test_a_malformed_file_is_refused(text: str, tmp_path: Path) -> None:
    with pytest.raises(field_owners.FieldOwnersError):
        field_owners.load_owners(_write(tmp_path, text))


def test_an_absent_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(field_owners.FieldOwnersError):
        field_owners.load_owners(tmp_path)


def test_a_block_is_keyed_by_owner() -> None:
    joined = field_owners.owned_block("t", _BLOCK, {"t": {"u": "rec-1", "g": "T1.1:c1", "x": "rec-1"}})
    assert joined["unproduced"] == {"rec-1": ["u"], "T1.1:c1": ["g"]} and joined["retired"] == {"rec-1": ["x"]}
    assert joined["produced"] == _BLOCK["produced"] and joined[field_owners.GAPS] == []


def test_each_side_without_the_other_is_a_gap() -> None:
    owners = {"t": {"u": "rec-1", "x": "rec-1", "e": "rec-1"}}
    unowned, unlisted = field_owners.owned_block("t", _BLOCK, owners)[field_owners.GAPS]
    assert unowned.startswith("t.g: listed as unwritten") and unlisted.startswith("t.e: ")
    assert len(field_owners.owned_block("t", _BLOCK, {})[field_owners.GAPS]) == 3


def test_an_owner_for_a_table_without_a_block_is_refused() -> None:
    with pytest.raises(field_owners.FieldOwnersError, match="ghost"):
        field_owners.owned_blocks({"t": _BLOCK, "ghost": None}, {"t": {}, "ghost": {"a": "rec-1"}})


def test_the_live_contracts_name_no_owner_and_the_file_names_all() -> None:
    owners = field_owners.load_owners(ROOT)
    listed = {}
    for table in canonical_tables():
        block = yaml.safe_load((ROOT / contract_rel(f"{table}.yaml")).read_text(encoding="utf-8"))["realization"]
        listed[table] = {*block.get("unproduced", []), *block.get("retired", [])}
    assert {t: set(c) for t, c in owners.items()} == {t: c for t, c in listed.items() if c}
    named = {owner for columns in owners.values() for owner in columns.values()}
    assert set(owner_recs(load_contracts(ROOT))) == {o for o in named if o.startswith("rec-")}
