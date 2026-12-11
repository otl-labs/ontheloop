"""Tests for validate_telemetry_lexicon_tables() -- PLAN-class-d-contract-enforcers.

Covers: green path against real Class A telemetry fixtures, a missing-Class-A-target red path,
a bad-collapses-target red path, ABSENT/EMPTY canonical_tables red paths, a missing-file red
path, and a malformed-YAML red path.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.contracts import validate_telemetry_lexicon_tables as lexicon_check
from scripts.checks.contracts.validate_telemetry_lexicon_tables import (
    LexiconTablesError,
    canonical_tables,
    copy_errors,
    validate_telemetry_lexicon_tables,
)

_CONTRACT_NAME = "telemetry-lexicon.yaml"


def _write_class_a(contracts_dir: Path, table: str) -> None:
    doc = {"contract": {"id": table, "class": "A", "contract_version": 1, "status": "ratified"}}
    (contracts_dir / f"{table}.yaml").write_text(yaml.dump(doc), encoding="utf-8")


def _write_lexicon(
    contracts_dir: Path,
    canonical_tables: list[str],
    collapses: dict[str, str] | None = None,
) -> None:
    doc = {"lexicon": {"model": {"canonical_tables": canonical_tables, "collapses": collapses or {}}}}
    (contracts_dir / _CONTRACT_NAME).write_text(yaml.dump(doc), encoding="utf-8")


class TestGreenPath:
    def test_all_tables_resolve_and_collapses_are_canonical(self, tmp_path: Path) -> None:
        for table in ("telemetry_sessions", "telemetry_observations"):
            _write_class_a(tmp_path, table)
        _write_lexicon(
            tmp_path,
            ["telemetry_sessions", "telemetry_observations"],
            {"telemetry_phases": "telemetry_observations (observation_type=phase)"},
        )

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert failed == []


class TestMissingClassATarget:
    def test_canonical_table_with_no_contract_file_fails(self, tmp_path: Path) -> None:
        _write_lexicon(tmp_path, ["telemetry_sessions"])

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("do not resolve to an existing Class A contract" in f for f in failed)

    def test_canonical_table_resolving_to_wrong_class_fails(self, tmp_path: Path) -> None:
        doc = {"contract": {"id": "telemetry_sessions", "class": "D", "contract_version": 1, "status": "active"}}
        (tmp_path / "telemetry_sessions.yaml").write_text(yaml.dump(doc), encoding="utf-8")
        _write_lexicon(tmp_path, ["telemetry_sessions"])

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("do not resolve to an existing Class A contract" in f for f in failed)

    def test_canonical_table_with_malformed_own_contract_fails(self, tmp_path: Path) -> None:
        (tmp_path / "telemetry_sessions.yaml").write_text("contract: [unterminated", encoding="utf-8")
        _write_lexicon(tmp_path, ["telemetry_sessions"])

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("do not resolve to an existing Class A contract" in f for f in failed)

    def test_canonical_table_contract_file_missing_contract_block_fails(self, tmp_path: Path) -> None:
        (tmp_path / "telemetry_sessions.yaml").write_text(yaml.dump({"version": 1}), encoding="utf-8")
        _write_lexicon(tmp_path, ["telemetry_sessions"])

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("do not resolve to an existing Class A contract" in f for f in failed)


class TestBadCollapsesTarget:
    def test_collapses_target_not_canonical_fails(self, tmp_path: Path) -> None:
        _write_class_a(tmp_path, "telemetry_sessions")
        _write_lexicon(
            tmp_path,
            ["telemetry_sessions"],
            {"telemetry_phases": "telemetry_not_canonical (observation_type=phase)"},
        )

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("collapses target(s) do not name a canonical table" in f for f in failed)


class TestAbsentEmptyTarget:
    def test_missing_lexicon_block_fails(self, tmp_path: Path) -> None:
        (tmp_path / _CONTRACT_NAME).write_text(yaml.dump({"version": 1}), encoding="utf-8")

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("missing or empty" in f for f in failed)

    def test_empty_canonical_tables_fails(self, tmp_path: Path) -> None:
        _write_lexicon(tmp_path, [])

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("missing or empty" in f for f in failed)


class TestMissingFile:
    def test_missing_contract_file_fails(self, tmp_path: Path) -> None:
        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("not found" in f for f in failed)


class TestMalformedYaml:
    def test_malformed_yaml_fails(self, tmp_path: Path) -> None:
        (tmp_path / _CONTRACT_NAME).write_text("lexicon: [unterminated", encoding="utf-8")

        failed: list[str] = []
        validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)

        assert any("could not read/parse" in f for f in failed)


class TestWiring:
    def test_wiring_registered_in_pre_and_full(self) -> None:
        pre_names = {step.name for step in registry.pre_sequence() if step.kind == "check"}
        full_names = {step.name for step in registry.full_sequence() if step.kind == "check"}

        assert "validate_telemetry_lexicon_tables" in pre_names
        assert "validate_telemetry_lexicon_tables" in full_names

    def test_wiring_resolves_via_registry(self) -> None:
        resolved = registry.resolve("validate_telemetry_lexicon_tables")

        assert callable(resolved)
        assert resolved is validate_telemetry_lexicon_tables


def _setup_facts(tmp_path: Path, terms: list[dict], contract_text: str | None = None) -> list[str]:
    field = {"type": "str", "iceberg_type": "string", "nullable": True, "description": "d"}
    doc = {
        "contract": {
            "id": "telemetry_transcripts",
            "class": "A",
            "contract_version": 1,
            "status": "draft",
            "description": "d",
            "projects_to": {"artifact": "a", "table": "telemetry_transcripts", "generator": "g"},
        },
        "fields": {
            "content": field,
            "purpose": {**field, "dq_intent": {"accepted_values": {"values": ["tool_input", "prompt"]}}},
        },
    }
    text = contract_text if contract_text is not None else yaml.safe_dump(doc)
    (tmp_path / "telemetry_transcripts.yaml").write_text(text, encoding="utf-8")
    lexicon = {"lexicon": {"model": {"canonical_tables": ["telemetry_transcripts"], "collapses": {}}, "terms": terms}}
    (tmp_path / _CONTRACT_NAME).write_text(yaml.dump(lexicon), encoding="utf-8")
    failed: list[str] = []
    validate_telemetry_lexicon_tables(failed, contracts_dir=tmp_path)
    return failed


def test_facts_entries_resolve(tmp_path: Path) -> None:
    good = {
        "term": "t",
        "aka": ["a"],
        "facts": ["telemetry_transcripts.content[purpose=tool_input]", "telemetry_transcripts.content#skill"],
    }
    assert _setup_facts(tmp_path, [good]) == []
    cases = {
        "missing field": {"facts": ["telemetry_transcripts.nope"]},
        "missing discriminator": {"facts": ["telemetry_transcripts.content[nodisc=x]"]},
        "two discriminators": {"facts": ["telemetry_transcripts.content[purpose=prompt,content=x]"]},
        "value outside accepted_values": {"facts": ["telemetry_transcripts.content[purpose=bogus]"]},
        "aka case": {"aka": ["Hash"], "facts": []},
        "aka duplicate": {"aka": ["a", "a"], "facts": []},
    }
    for label, extra in cases.items():
        assert _setup_facts(tmp_path, [{"term": "t", **extra}]), label


def test_facts_entry_rejects_non_address(tmp_path: Path) -> None:
    assert _setup_facts(tmp_path, [{"term": "t", "facts": [{"address": "telemetry_transcripts.content"}]}])
    assert _setup_facts(tmp_path, [{"term": "t", "facts": ["the content column, a text"]}])


def test_facts_entry_on_an_unloadable_contract_fails(tmp_path: Path) -> None:
    failed = _setup_facts(
        tmp_path, [{"term": "t", "facts": ["telemetry_transcripts.content"]}], contract_text="contract: [not a mapping]\n"
    )
    assert any("names no resolved field" in f for f in failed)


def test_table_and_column_copies_equal_contracts() -> None:
    assert copy_errors(canonical_tables()) == []


def _live_copies() -> dict:
    return lexicon_check._gather_copies()


_SET_LEGS = [k for k in _live_copies() if k != "columns"]


@pytest.mark.parametrize("leg", _SET_LEGS)
@pytest.mark.parametrize("drift", ["loses", "gains"])
def test_copy_leg_reports_drift(leg: str, drift: str) -> None:
    copies = _live_copies()
    held = set(copies[leg])
    if drift == "loses":
        held.discard(sorted(held)[0])
    else:
        held.add("telemetry_extra")
    copies[leg] = held
    errors = copy_errors(canonical_tables(), copies)
    assert len(errors) == 1 and errors[0].startswith(leg)


def test_column_tuple_drift_is_reported() -> None:
    table = canonical_tables()[0]
    copies = _live_copies()
    cols, known = copies["columns"][table]
    copies["columns"][table] = ((*cols, cols[0]), known)
    errors = copy_errors(canonical_tables(), copies)
    assert any("duplicated columns" in e and table in e for e in errors)
    copies["columns"][table] = (cols[1:], known)
    assert any("missing" in e and table in e for e in copy_errors(canonical_tables(), copies))
    del copies["columns"][table]
    assert any("no tuple mapped" in e and table in e for e in copy_errors(canonical_tables(), copies))


def test_empty_health_sql_copy_is_an_error() -> None:
    copies = _live_copies()
    leg = "src/common/ducklake_event_read_sql.py TELEMETRY_HEALTH_SQL"
    copies[leg] = set()
    assert any(e.startswith(leg) and "no table names" in e for e in copy_errors(canonical_tables(), copies))


def test_canonical_tables_reader(tmp_path: Path) -> None:
    _write_lexicon(tmp_path, ["b_table", "a_table"])
    assert canonical_tables(tmp_path) == ("b_table", "a_table")
    for body in ([], ["x", 3], ["x", "x"]):
        _write_lexicon(tmp_path, body)
        with pytest.raises(LexiconTablesError):
            canonical_tables(tmp_path)
    (tmp_path / _CONTRACT_NAME).write_text("lexicon: [unclosed", encoding="utf-8")
    with pytest.raises(LexiconTablesError):
        canonical_tables(tmp_path)
    (tmp_path / _CONTRACT_NAME).unlink()
    with pytest.raises(LexiconTablesError):
        canonical_tables(tmp_path)


def test_gather_failure_is_one_error_line(monkeypatch: pytest.MonkeyPatch) -> None:
    for exc in (ImportError, KeyError, ValueError, TypeError, AttributeError, OSError, yaml.YAMLError):

        def boom(exc: type = exc) -> dict:
            raise exc("nope")

        monkeypatch.setattr(lexicon_check, "_gather_copies", boom)
        errors = copy_errors(("t",))
        assert len(errors) == 1 and "could not gather" in errors[0]
