"""Unit cases for scripts/checks/contracts/_ops_rule_bindings.py: ops.yaml has no write-time role and is never stricter
than the contract (one-way), and the status vocabulary legs (rec-4158)."""

from __future__ import annotations

import ast
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts import _ops_rule_bindings as bindings
from scripts.checks.contracts import _rule_grammar as grammar

_REPO = Path(__file__).resolve().parents[3]
_OPS = "config/agent/data_quality/ops.yaml"
_EARLIER_NN = "exclude_before is earlier than the contract's not_null date"
_EARLIER_AV = "exclude_before is earlier than the contract's accepted_values"
_PERSONAS = tuple(f"docs/contracts/personas/{n}.yaml" for n in ("plan_agent", "implement_agent", "code_reviewer"))
_READS = "src/common/ducklake_named_reads.py"
_SCD2 = "src/common/ducklake_scd2_schema.py"
_SOURCES = (_OPS, _SCD2, "src/schemas/rec.py", _READS, *_PERSONAS)


@pytest.fixture
def recs() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    fields, intents, _ = grammar.read_table("ops_recommendations", _REPO / "docs/contracts", _REPO)
    return fields, intents


def _root(tmp_path: Path) -> Path:
    for rel in _SOURCES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(_REPO / rel, tmp_path / rel)
    return tmp_path


def _ops_with(tmp_path: Path, column: str, tests: list[Any]) -> Path:
    (tmp_path / _OPS).parent.mkdir(parents=True, exist_ok=True)
    doc = {"tables": {"ops_recommendations": {"columns": {column: {"tests": tests}}}}}
    (tmp_path / _OPS).write_text(yaml.safe_dump(doc), encoding="utf-8")
    return tmp_path


def test_the_real_tree_agrees(recs) -> None:
    assert bindings.binding_errors(_REPO, *recs) == []


def test_ops_yaml_has_no_write_time_role_and_is_never_stricter(tmp_path: Path, recs) -> None:
    fields, intents = recs
    assert "write_time" not in (_REPO / _OPS).read_text(encoding="utf-8")
    assert bindings._ops_yaml_errors(_REPO, intents) == []
    # a write_time key anywhere is refused
    doc = {"tables": {"ops_recommendations": {"columns": {"title": {"tests": [{"not_null": {"write_time": False}}]}}}}}
    (tmp_path / _OPS).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / _OPS).write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert any("`write_time` key remains" in e for e in bindings._ops_yaml_errors(tmp_path, intents))


@pytest.mark.parametrize(
    ("column", "tests", "message"),
    [
        ("risk", [{"not_null": {"exclude_before": "2026-05-01"}}], None),
        ("risk", [{"not_null": {"exclude_before": "2026-06-01"}}], None),
        (
            "risk",
            [{"not_null": {"exclude_before": "2026-01-01"}}],
            _EARLIER_NN,
        ),
        ("risk", [{"not_null": {}}], _EARLIER_NN),
        ("risk", [{"not_null": {"enforced": False}}], None),
        ("ghost", [{"not_null": {}}], "column the contract does not declare"),
        ("ghost", [{"expression": {"sql": "1 = 1"}}], None),
        ("risk", [{"accepted_values": {"values": ["low"], "exclude_before": "2026-05-01"}}], None),
        ("risk", [{"accepted_values": {"values": ["low", "extreme"], "exclude_before": "2026-05-01"}}], "not a subset"),
        ("risk", [{"accepted_values": {"values": ["low"]}}], _EARLIER_AV),
        ("title", ["a_bare_name_is_not_a_rule", {}], "test entry {} must be a name or a single-key mapping"),
        ("risk", ["not_null"], "exclude_before"),
        ("risk", [{"expression": {"sql": "1 = 1"}}], None),
    ],
)
def test_ops_yaml_is_never_stricter_than_the_contract(tmp_path: Path, recs, column, tests: list[Any], message) -> None:
    errors = bindings._ops_yaml_errors(_ops_with(tmp_path, column, tests), recs[1])
    if message is None:
        assert errors == []
    else:
        assert any(message in e for e in errors), errors


def test_not_null_with_no_declared_contract_leg_is_stricter(tmp_path: Path, recs) -> None:
    _, intents = recs
    no_leg = {**intents, "risk": {k: v for k, v in intents["risk"].items() if k != "not_null"}}
    errors = bindings._ops_yaml_errors(_ops_with(tmp_path, "risk", [{"not_null": {}}]), no_leg)
    assert any("ops.yaml risk.not_null: stricter than the contract" in e for e in errors), errors


def test_status_sources_fail_closed(tmp_path: Path, recs) -> None:
    _, intents = recs
    root = _root(tmp_path)
    assert bindings._status_errors(root, intents) == []
    (root / "src/schemas/rec.py").write_text("OTHER = 1\n", encoding="utf-8")
    errors = bindings._status_errors(root, intents)
    assert any("could not read the RecRecord status Literal" in e for e in errors)
    (root / "src/common/ducklake_scd2_schema.py").write_text("STATUS_TRANSITIONS = {}\n", encoding="utf-8")
    assert any("STATUS_TRANSITIONS enforced set" in e for e in bindings._status_errors(root, intents))
    (root / "src/common/ducklake_scd2_schema.py").write_text("STATUS_TRANSITIONS = build()\n", encoding="utf-8")
    assert any("STATUS_TRANSITIONS enforced set" in e for e in bindings._status_errors(root, intents))
    drifted = {**intents, "status": {"accepted_values": {"values": ["open"]}}}
    assert any(
        "status vocabulary: the contract's ['open'] differs" in e
        for e in bindings._status_errors(_root(tmp_path / "b"), drifted)
    )


def test_unreadable_inputs_raise_for_the_entry_to_report(tmp_path: Path, recs) -> None:
    (tmp_path / _OPS).parent.mkdir(parents=True, exist_ok=True)
    with pytest.raises(OSError):
        bindings.binding_errors(tmp_path, *recs)
    root = _root(tmp_path / "b")
    (root / "src/schemas/rec.py").write_text("x = (\n", encoding="utf-8")
    with pytest.raises(SyntaxError):
        bindings.binding_errors(root, *recs)


def test_module_assign_reads_plain_and_annotated_assignments() -> None:
    tree = ast.parse("PLAIN = {'a'}\nTYPED: frozenset[str] = frozenset({'b'})\n")
    assert bindings._literal_strings(bindings._module_assign(tree, "PLAIN")) == ["a"]
    assert bindings._literal_strings(bindings._module_assign(tree, "TYPED")) == ["b"]
    assert bindings._module_assign(tree, "ABSENT") is None


def test_literal_strings_refuses_anything_that_is_not_a_literal_collection() -> None:
    assert bindings._literal_strings(ast.parse("frozenset(build())", mode="eval").body) is None
    assert bindings._literal_strings(ast.parse("'text'", mode="eval").body) is None


def _edit_text(root: Path, rel: str, old: str, new: str) -> None:
    text = (root / rel).read_text(encoding="utf-8")
    assert old in text, (rel, old)
    (root / rel).write_text(text.replace(old, new, 1), encoding="utf-8")


def _status_sets_cases() -> list[Any]:
    def sets(value: Any) -> Any:
        return lambda fields, root: fields["status"].__setitem__("status_sets", value)

    def writer(old: str, new: str) -> Any:
        return lambda fields, root: _edit_text(root, _SCD2, old, new)

    return [
        pytest.param(
            writer('"closed", "declined", "superseded"})', '"closed", "declined"})'), "resolved", id="resolved-moved"
        ),
        pytest.param(
            writer('_ACTIVE_REC_STATUSES = frozenset({"open"})', '_ACTIVE_REC_STATUSES = frozenset({"open", "failed"})'),
            "active",
            id="active-moved",
        ),
        pytest.param(lambda fields, root: fields["status"].pop("status_sets"), "exactly the keys", id="absent"),
        pytest.param(
            writer("STATUS_TRANSITIONS: dict", "STATUS_TRANSITIONS_RENAMED: dict"),
            "could not read the STATUS_TRANSITIONS active set",
            id="writer-unreadable",
        ),
        pytest.param(sets({"open": ["open"]}), "exactly the keys", id="resolved-key-missing"),
        pytest.param(
            sets({"open": "open", "resolved": ["closed", "declined", "superseded"]}), "lists of strings", id="open-string"
        ),
        pytest.param(
            sets({"open": ["open", "closed"], "resolved": ["closed", "declined", "superseded"]}), "overlap", id="overlap"
        ),
        pytest.param(
            sets({"open": ["open", "paused"], "resolved": ["closed", "declined", "superseded"]}),
            "outside the status vocabulary",
            id="outside",
        ),
        pytest.param(
            sets({"open": ["open"], "resolved": ["closed", "declined", "superseded"], "terminal": ["failed"]}),
            "exactly the keys",
            id="extra-key",
        ),
    ]


@pytest.mark.parametrize(("mutate", "message"), _status_sets_cases())
def test_status_sets_equal_the_writer(tmp_path: Path, recs, mutate, message: str) -> None:
    fields, intents = recs
    fields = yaml.safe_load(yaml.safe_dump(fields))
    root = _root(tmp_path)
    mutate(fields, root)
    errors = bindings._status_sets_errors(root, fields, intents)
    assert any(message in e for e in errors), errors
    assert bindings._status_sets_errors(_root(tmp_path / "ok"), recs[0], intents) == []


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('Literal["XS", "S", "M", "L", "XL"]', 'Literal["XS", "S", "M", "L"]', "RecPayload.effort Literal"),
        (
            'DqAcceptedValues(values=("low", "medium", "high"))',
            'DqAcceptedValues(values=("low", "medium"))',
            "RecPayload.risk DqAcceptedValues",
        ),
        (
            'Literal["low", "medium", "high"],\n        DqNotNull(write_time=True),',
            "RISK_ALIAS,\n        DqNotNull(write_time=True),",
            "RecPayload.risk Literal",
        ),
        ("    risk: Annotated[", "    risk_gone: Annotated[", "RecPayload.risk is missing"),
        ("    risk: Annotated[", "    risk: list[", "RecPayload.risk Literal"),
    ],
)
def test_rec_model_fields_bound(tmp_path: Path, recs, old: str, new: str, message: str) -> None:
    root = _root(tmp_path)
    assert bindings._rec_model_errors(root, recs[1]) == []
    _edit_text(root, "src/schemas/rec.py", old, new)
    errors = bindings._rec_model_errors(root, recs[1])
    assert any(message in e and "src/schemas/rec.py" in e for e in errors), errors


def test_persona_enum_missing_fails(tmp_path: Path, recs) -> None:
    root = _root(tmp_path)
    assert bindings._persona_errors(root, recs[1]) == []
    plan = _PERSONAS[0]
    _edit_text(root, plan, "risk: {type: string, enum: [low, medium, high]}", "risk: {type: string}")
    assert any("no risk enum found" in e and plan in e for e in bindings._persona_errors(root, recs[1]))
    root = _root(tmp_path / "second")
    _edit_text(root, plan, "risk: {type: string, enum: [low, medium, high]}", "risk: {type: string, enum: low}")
    assert any("not a list" in e and plan in e for e in bindings._persona_errors(root, recs[1]))
    root = _root(tmp_path / "unreadable")
    (root / plan).write_text("a: [unclosed\n", encoding="utf-8")
    assert any(f"could not read {plan}" in e for e in bindings._persona_errors(root, recs[1]))
    root = _root(tmp_path / "later")
    (root / plan).write_text(
        (root / plan).read_text(encoding="utf-8") + "extra:\n  input:\n    risk: {type: string, enum: [low]}\n",
        encoding="utf-8",
    )
    assert any("differs from the risk enum ['low']" in e for e in bindings._persona_errors(root, recs[1]))


@pytest.mark.parametrize(
    ("clause", "value"),
    [
        ("status='in_progress'", "in_progress"),
        ("status <> 'paused'", "paused"),
        ("status IN ('open', 'paused')", "paused"),
        ("\"status\" = 'paused'", "paused"),
    ],
)
def test_named_read_status_literals(tmp_path: Path, recs, clause: str, value: str) -> None:
    root = _root(tmp_path)
    assert bindings._named_read_errors(root, recs[1]) == []
    (root / _READS).write_text(
        (root / _READS).read_text(encoding="utf-8") + f'\nQ = "SELECT 1 WHERE {clause}"\n', encoding="utf-8"
    )
    errors = bindings._named_read_errors(root, recs[1])
    assert any(_READS in e and f"'{value}'" in e for e in errors), errors
