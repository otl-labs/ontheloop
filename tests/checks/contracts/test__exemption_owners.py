"""Mirror tests for the reader of ontheloop/warehouse/exemption_owners.yaml: shapes refused, the join, and every reader of
an exemption's owner or date seeing it. The file's name above also makes the fast tier run this module when only it changes."""

from __future__ import annotations

import copy
import datetime as dt
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

import scripts.field_semantics_event_projection as events
import scripts.field_semantics_rule_projection as projection
from scripts.checks.contracts import _exemption_owners as owners
from scripts.checks.contracts import validate_ops_rule_source as rule_source
from scripts.checks.contracts import validate_temporary_exemption_review as review
from scripts.checks.contracts._manifest import ENTRIES
from scripts.checks.contracts._rule_ratchet import LINEAGE_REL, field_semantics_rel
from scripts.contract_rules import DeclaredRule
from scripts.paths import role_rel

ROOT = Path(__file__).resolve().parents[3]
_STAGED = {"class": "temporary", "reason": "staged"}
_ROW = {"owner": "rec-7", "review_by": "2027-01-31"}
_ROWS = {"ops_demo": {"title": {"min_length": _ROW}}}


def _intents(**exemption: Any) -> dict[str, Any]:
    return {"title": {"min_length": {"value": 2}, "write_time_exemptions": {"min_length": exemption or _STAGED}}}


def _write_rows(root: Path, rows: Any) -> None:
    path = root / role_rel(owners.ROLE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rows if isinstance(rows, str) else yaml.safe_dump({"owners": rows}), encoding="utf-8")


def _tree(root: Path, rows: Any = None, **exemption: Any) -> Path:
    contract = {
        "governance": {"table_class": "SCD2"},
        "fields": {name: {"type": "str", "dq_intent": intent} for name, intent in _intents(**exemption).items()},
    }
    files = {
        "docs/contracts/ops_demo.yaml": contract,
        field_semantics_rel(): {"ops_tables": {"ops_demo": {}}},
        LINEAGE_REL: {"allowed_values": {"registry": "sources.yaml", "key": "canonical_id"}},
        "sources.yaml": {"entries": [{"canonical_id": "demo"}]},
        rule_source.CHECK_REL: "present at the merge-base",
    }
    for rel, doc in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(yaml.safe_dump(doc), encoding="utf-8")
    if rows is not None:
        _write_rows(root, rows)
    return root


def _committed(root: Path) -> Path:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        [*who, "commit", "-qm", "x"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return root


def _rule_source(root: Path) -> list[str]:
    failed: list[str] = []
    rule_source.validate_ops_rule_source(failed, root=root)
    return failed


def test_a_row_gives_the_exemption_its_owner_and_date() -> None:
    declared = _intents()
    before = copy.deepcopy(declared)
    joined = owners.owned_intents("ops_demo", declared, _ROWS)
    assert joined["title"]["write_time_exemptions"]["min_length"] == {**_STAGED, **_ROW}
    assert joined["title"]["min_length"] == {"value": 2} and declared == before


@pytest.mark.parametrize(
    "text",
    [
        "",
        "owners: [a]",
        "other: {}",
        "owners: {}\nmore: 1",
        "owners: {t: {}}",
        "owners: {t: {c: }}",
        "owners: {t: {c: {k: rec-1}}}",
        "owners: {t: {c: {k: {review_by: '2027-01-31'}}}}",
        "owners: {t: {c: {k: {owner: rec-1, why: x}}}}",
        "owners: {t: {c: {1: {owner: rec-1}}}}",
        "owners: {t: {c: {k: {owner: rec-1}}}",
    ],
)
def test_a_malformed_file_is_refused(text: str, tmp_path: Path) -> None:
    _write_rows(tmp_path, text)
    with pytest.raises(owners.ExemptionOwnersError):
        owners.load_owners(tmp_path)


def test_no_file_means_no_rows(tmp_path: Path) -> None:
    assert owners.load_owners(tmp_path) == {}


@pytest.mark.parametrize(
    ("rows", "exemption", "message"),
    [
        ({"title": {"min_length": _ROW}}, {**_STAGED, "owner": "rec-7"}, "repeats what the contract states"),
        ({"title": {"min_length": _ROW}}, {**_STAGED, "review_by": "2027-01-31"}, "repeats what the contract states"),
        ({"title": {"min_length": _ROW}}, {"class": "repository_state", "reason": "r"}, "only for an exemption of class"),
        ({"title": {"min_length": _ROW, "pattern": _ROW}}, _STAGED, r"names \['pattern'\]"),
        ({"absent": {"min_length": _ROW}}, _STAGED, r"absent names \['min_length'\]"),
    ],
)
def test_a_row_that_does_not_fit_its_exemption_is_refused(rows: Any, exemption: dict[str, Any], message: str) -> None:
    with pytest.raises(owners.ExemptionOwnersError, match=message):
        owners.owned_intents("ops_demo", _intents(**exemption), {"ops_demo": rows})


def test_the_rule_check_reads_the_owner_from_either_place_and_refuses_neither(tmp_path: Path) -> None:
    assert _rule_source(_tree(tmp_path / "file", _ROWS)) == []
    assert _rule_source(_tree(tmp_path / "contract", **_STAGED, **_ROW)) == []
    failed = _rule_source(_tree(tmp_path / "neither"))
    assert any("needs an owner" in f for f in failed) and any("needs a review_by" in f for f in failed)


def test_the_rule_check_refuses_a_bad_row(tmp_path: Path) -> None:
    root = _tree(tmp_path, _ROWS)
    _write_rows(root, {**_ROWS, "ops_absent": _ROWS["ops_demo"]})
    assert ["ops_absent names no table" in f for f in _rule_source(root)] == [True]
    (root / "docs/contracts/ops_absent.yaml").write_text("fields: {}", encoding="utf-8")
    assert ["ops_absent names no table" in f for f in _rule_source(root)] == [True], "a contract no rule check covers"
    _write_rows(root, {"ops_demo": {"title": {"min_length": {**_ROW, "owner": "someone"}}}})
    assert ["must be a rec id" in f for f in _rule_source(root)] == [True]
    _write_rows(root, {"ops_demo": {"title": {"pattern": _ROW}}})
    assert [f.split("ops_demo: ")[-1].startswith(role_rel(owners.ROLE)) for f in _rule_source(root)] == [True]
    _write_rows(root, "owners: [a]")
    assert any("must hold one mapping" in f for f in _rule_source(root))


def test_a_file_that_cannot_be_read_is_reported_under_its_own_name(tmp_path: Path) -> None:
    failed = _rule_source(_tree(tmp_path, "owners: [a]"))
    assert any("must hold one mapping, owners" in f for f in failed)
    assert not any("contract unreadable" in f for f in failed)


def test_a_later_date_in_the_file_alone_still_needs_its_entry(tmp_path: Path) -> None:
    root = _committed(_tree(tmp_path, _ROWS))
    assert _rule_source(root) == []
    _write_rows(root, {"ops_demo": {"title": {"min_length": {**_ROW, "review_by": "2027-06-30"}}}})
    failed = _rule_source(root)
    assert len(failed) == 1 and "review_by moved later (2027-01-31 -> 2027-06-30)" in failed[0]


def test_moving_an_owner_into_the_file_is_no_change(tmp_path: Path) -> None:
    root = _committed(_tree(tmp_path, **_STAGED, **_ROW))
    assert _rule_source(_tree(root, _ROWS)) == []


def test_a_date_in_the_file_lapses(tmp_path: Path) -> None:
    root = _tree(tmp_path, _ROWS)
    assert review.lapsed_errors(root, dt.date(2027, 1, 31)) == ([], 1)
    errors, _ = review.lapsed_errors(root, dt.date(2027, 2, 1))
    assert len(errors) == 1 and "owner rec-7" in errors[0]


def test_both_projections_carry_the_joined_exemption(monkeypatch: pytest.MonkeyPatch) -> None:
    rule = DeclaredRule("ops_demo", "title", "min_length", {"value": 2}, exemption=_STAGED)
    monkeypatch.setattr(projection, "load_owners", lambda _root: _ROWS)
    monkeypatch.setattr(projection, "declared_rules", lambda _table: (rule,))
    columns = projection.project_row_rules("ops_demo", {"title": {"sql_type": "VARCHAR"}})
    assert columns["title"]["write_time_exemptions"] == {"min_length": {**_STAGED, **_ROW}}
    monkeypatch.setattr(events, "load_owners", lambda _root: _ROWS)
    monkeypatch.setattr(events, "read_intents", lambda *_args, **_kwargs: _intents())
    intents = events._effective_intents("ops_demo", {})
    assert intents["title"]["write_time_exemptions"] == {"min_length": {**_STAGED, **_ROW}}


def test_the_file_of_this_repository_reads() -> None:
    assert set(owners.load_owners(ROOT)) <= {p.stem for p in (ROOT / "docs/contracts").glob("*.yaml")}


def test_a_change_to_the_file_alone_runs_both_checks() -> None:
    globs = {entry.name: entry.pre_globs or () for entry in ENTRIES}
    for check in ("validate_ops_rule_source", "validate_write_time_enforcement_conformance"):
        assert f"role:{owners.ROLE}" in globs[check], check
