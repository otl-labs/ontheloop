"""The portal refuses a new or changed acceptance that the merge closer cannot judge (rec-6322)."""

from __future__ import annotations

import pytest

from scripts.ops_portal import source_registry
from scripts.ops_portal.acceptance_lint import registered_probe
from scripts.ops_portal.risk_scoring import load_capabilities
from scripts.ops_portal.write_validators import gate_write
from tests.fixtures.ducklake_fakes import ops_rec_fields
from tests.fixtures.ops_rec_rows import reader_rec_row

NODE = "bin/venv-python -m pytest tests/test_x.py::test_y -q"
CHAIN = "grep -q a scripts/x.py && grep -q b scripts/x.py"


def _insert(**fields: object) -> None:
    gate_write("ops_recommendations", {**ops_rec_fields(), **fields}, insert=True)


def _update(existing: dict, **fields: object) -> None:
    gate_write("ops_recommendations", {**existing, **fields}, insert=False, existing=existing)


def test_writer_refuses_a_grep_only_acceptance() -> None:
    for refused in (CHAIN, "grep -v old scripts/x.py", "test -f docs/x.md && grep -q y docs/x.md", f"{CHAIN} && {NODE}"):
        with pytest.raises(ValueError, match="not closable for source 'planning'") as caught:
            _insert(acceptance=refused, source="planning")
        for part in ("::<test>", "need not exist yet", "none registered", "keep only the pytest command"):
            assert part in str(caught.value), part
    _insert(acceptance=NODE, source="planning")


def test_a_probe_is_admitted_for_its_own_source_only() -> None:
    probe = f"{registered_probe('tf_drift', '--assert-record')} green"
    _insert(acceptance=probe, source="tf_drift")
    with pytest.raises(ValueError, match="not closable for source 'planning'"):
        _insert(acceptance=probe, source="planning")


def test_an_update_is_judged_when_the_acceptance_or_the_source_changes() -> None:
    legacy = reader_rec_row(acceptance=CHAIN, source="planning", dependencies=[])
    _update(legacy, priority="High")
    with pytest.raises(ValueError, match="not closable"):
        _update(legacy, acceptance=f"{CHAIN} && true")
    _update(legacy, acceptance=NODE)
    probe = f"{registered_probe('tf_drift', '--assert-record')} green"
    drift = reader_rec_row(acceptance=probe, source="tf_drift", dependencies=[])
    with pytest.raises(ValueError, match="(?s)not closable for source 'manual'.*send a closable acceptance with it"):
        _update(drift, source="manual")


def test_every_other_input_form_has_its_outcome() -> None:
    probe = f"{registered_probe('tf_drift', '--assert-record')} green"
    for source in (None, "Autonomous Postflight Cleanup"):  # no source on an old row; a source with no registered probe
        row = reader_rec_row(acceptance=CHAIN, source=source, dependencies=[])
        _update(row, priority="High")
        _update(row, acceptance=NODE)
        for refused in (f"{CHAIN} && true", probe):
            with pytest.raises(ValueError, match="not closable for source"):
                _update(row, acceptance=refused)
    legacy = reader_rec_row(acceptance=CHAIN, source="planning", dependencies=[])
    _update(legacy, source="tf_drift", acceptance=probe)
    for empty in (None, ""):  # presence is the not_null and min_length legs' rule, not this one's
        with pytest.raises(ValueError, match="row rule (not_null|min_length)"):
            _insert(acceptance=empty, source="planning")
    for several in ([NODE], [{"type": "command", "command": NODE}]):
        with pytest.raises(ValueError, match="expected str, got list"):
            _update(legacy, acceptance=several)


def test_the_binding_and_its_probe_list_keep_the_lint_leash() -> None:
    leashed = load_capabilities()["boundary_patterns"]
    for path in (
        *source_registry.part_rels(),
        "scripts/ops_portal/write_validators.py",
        "scripts/checks/ops_governance/validate_acceptance_literals.py",
        "tests/ops_portal/test_write_validators_closable.py",
    ):
        assert any(pattern in path for pattern in leashed), path
