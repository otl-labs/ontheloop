"""The one decision id parser (rec-5823, Decision 294 cl.7)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts.validate_project_configuration import ProjectConfigurationBody, _check_layers
from scripts.decisions.ids import (
    BadDecisionId,
    DecisionId,
    IdGrammarError,
    authored_decision_id,
    dec_number,
    decision_number,
    load_id_grammar,
    parse_decision_id,
)
from scripts.paths import contract

pytestmark = pytest.mark.unit


def _grammar_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "decision-entry.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def test_parse_decision_id_reads_id_grammar(tmp_path: Path) -> None:
    assert parse_decision_id("otl-196#c6") == DecisionId("otl", 196, 6)
    assert parse_decision_id("dec-001") == DecisionId("dec", 1)
    other = _grammar_file(
        tmp_path, "id_grammar: {pattern: '^(?P<issuer>adr)/(?P<number>[0-9]+)(?:[.](?P<clause>[0-9]+))?$'}\n"
    )
    grammar = load_id_grammar(other)
    assert parse_decision_id("adr/7.2", grammar=grammar) == DecisionId("adr", 7, 2)
    with pytest.raises(BadDecisionId, match="does not match id_grammar.pattern"):
        parse_decision_id("otl-196", grammar=grammar)
    loose = load_id_grammar(
        _grammar_file(tmp_path, "id_grammar: {pattern: '^(?P<issuer>dec)-(?P<number>[0-9]+)(?:#c(?P<clause>[a-z]+))?$'}\n")
    )
    with pytest.raises(BadDecisionId):
        parse_decision_id("dec-7#cx", grammar=loose)
    optional = load_id_grammar(
        _grammar_file(tmp_path, "id_grammar: {pattern: '^(?P<issuer>dec)(?:-(?P<number>[0-9]+))?(?P<clause>)$'}\n")
    )
    with pytest.raises(BadDecisionId):
        parse_decision_id("dec", grammar=optional)


@pytest.mark.parametrize("raw", ["otl-196", "otl-196#c12", "dec-084", "otl-1000#c1"])
def test_canonical_text_round_trips(raw: str) -> None:
    assert str(parse_decision_id(raw)) == raw


@pytest.mark.parametrize(
    ("raw", "text"),
    [("dec-75", "dec-075"), ("dec-0075", "dec-075"), ("dec:75", "dec-075"), ("Decision 75", "dec-075"), ("dec-1", "dec-001")],
)
def test_legacy_forms_normalise_to_dec(raw: str, text: str) -> None:
    assert str(parse_decision_id(raw, legacy=True)) == text
    with pytest.raises(BadDecisionId):
        parse_decision_id(raw)


@pytest.mark.parametrize(
    "raw", ["otl-75", "otl:196", "OTL-196", "dec-0", "Decision 264 cl.4", "dec-75#c1", "otl-196\n", "75", ""]
)
def test_unknown_forms_are_refused_even_as_legacy(raw: str) -> None:
    with pytest.raises(BadDecisionId):
        parse_decision_id(raw, legacy=True)
    with pytest.raises(BadDecisionId):
        parse_decision_id("dec-00", legacy=True)


def test_otl_id_is_authored_upstream_only() -> None:
    assert authored_decision_id("otl-196", upstream=True) == DecisionId("otl", 196)
    assert authored_decision_id("dec-001", upstream=False) == DecisionId("dec", 1)
    with pytest.raises(BadDecisionId, match="On The Loop id"):
        authored_decision_id("otl-196", upstream=False)
    with pytest.raises(TypeError):
        authored_decision_id("otl-196")  # type: ignore[call-arg]
    assert parse_decision_id("otl-196") == DecisionId("otl", 196)


@pytest.mark.parametrize(
    ("ref", "number"),
    [("dec-184", 184), ("otl-184", 184), ("otl-184#c9", None), ("dec-84", None), ("dec:184", None), ("Decision 184", None)],
)
def test_only_the_id_of_a_whole_decision_has_a_number(ref: str, number: int | None) -> None:
    assert decision_number(ref) == number


def test_a_number_is_read_with_the_grammar_the_caller_loaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    body = r"id_grammar: {pattern: '(?P<issuer>adr)/(?P<number>\d+)(?:[.](?P<clause>\d+))?'}"
    grammar = load_id_grammar(_grammar_file(tmp_path, body))
    monkeypatch.setattr("scripts.decisions.ids.contract_schema", lambda name: tmp_path / "absent.yaml")
    assert [decision_number(ref, grammar=grammar) for ref in ("adr/7", "adr/7.2", "dec-184")] == [7, None, None]


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("{}", "KeyError"),
        ("id_grammar: {pattern: '('}", "error"),
        ("[", "ParserError"),
        ("id_grammar: {pattern: otl}", "names no"),
    ],
)
def test_unusable_grammar_fails_closed(tmp_path: Path, body: str, reason: str) -> None:
    with pytest.raises(IdGrammarError, match=reason):
        load_id_grammar(_grammar_file(tmp_path, body))
    (tmp_path / "bytes.yaml").write_bytes(b"\xff")
    with pytest.raises(IdGrammarError, match="UnicodeDecodeError"):
        load_id_grammar(tmp_path / "bytes.yaml")
    with pytest.raises(IdGrammarError, match="FileNotFoundError"):
        load_id_grammar(tmp_path / "absent.yaml")


def test_settings_registry_reads_ids_through_the_parser(tmp_path: Path) -> None:
    live = yaml.safe_load(contract("project-configuration.yaml").read_text(encoding="utf-8"))
    body = ProjectConfigurationBody.model_validate(live)
    _grammar_file(tmp_path, "id_grammar: {pattern: '^otl-[0-9]+#c[0-9]+$'}\n")
    assert _check_layers(body, tmp_path, set()) == [
        "decision-entry.yaml id_grammar.pattern cannot be used for rule (q): IdGrammarError"
    ]


def test_dec_number_reads_a_legacy_id_and_nothing_else() -> None:
    read = {text: dec_number(text) for text in ("dec-7", "dec-007", "dec-1000", "dec-0", "dec-7x", "otl-7", "")}
    assert read == {"dec-7": 7, "dec-007": 7, "dec-1000": 1000, "dec-0": None, "dec-7x": None, "otl-7": None, "": None}
