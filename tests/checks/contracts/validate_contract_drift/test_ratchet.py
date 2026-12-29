"""VP step 8: the ratchet -- typing, direction, the ratified marker path, and the base-absent
bootstrap. Fixtures carry both pins (migration-step-3-grandfathering, narrowed to two by rec-3059
wave 2: grandfathered_max, status_active_max) since scripts/checks/contracts/_ratchet.py's
validate_ratchet_pins reports a missing-pin error for any pin absent from the ratchet: block."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks.contracts import _population, _ratchet
from scripts.checks.verification import _role_at_ref
from scripts.paths import use_project
from scripts.paths.roles import ROLES_REL
from tests.fixtures.project_root import make_fixture_project

from .conftest import validate_contract_drift

_ROWS = "population.yaml"
_ROWS_REL = "ontheloop/contracts/population.yaml"
_OWN = "own"


def _population_yaml() -> str:
    return (
        "contract:\n"
        "  id: contract-population\n"
        "  class: D\n"
        "  contract_version: 1\n"
        "  status: ratified\n"
        "  ratified_via: test-decision\n"
        "  subject: contract-population\n"
        "  evaluator:\n"
        "    check: validate_contract_drift\n"
        "amendment_log: []\n"
    )


def _rows_yaml(pin: int, *, marker: str = "", status_active_max: int = 0) -> str:
    return f"ratchet:\n  grandfathered_max: {pin}{marker}\n  status_active_max: {status_active_max}\n"


def _tree(tmp_path, write_contract, rows: str) -> None:
    write_contract(tmp_path, "contract-population.yaml", _population_yaml())
    (tmp_path / _OWN).mkdir()
    (tmp_path / _OWN / _ROWS).write_text(rows, encoding="utf-8")


class TestRatchet:
    def test_unmarked_increase_fails(self, tmp_path, install_fake_git, write_contract, FakeGit) -> None:
        write_contract(tmp_path, _ROWS, _rows_yaml(25))
        install_fake_git(
            FakeGit(
                merge_base_rc=0,
                merge_base="BASE0000",
                ls_tree=[],
                show_map={_ROWS_REL: _rows_yaml(21)},
            )
        )
        pin_value, pin_errors = _population.validate_ratchet_pin(tmp_path / _ROWS)
        assert pin_value == 25 and pin_errors == []
        violations = _ratchet.check_pin_direction(
            "grandfathered_max",
            tmp_path / _ROWS,
            pin_value,
            base_reader=lambda rel: _rows_yaml(21) if rel == _ROWS_REL else None,
        )
        assert violations and "unauthorized" in violations[0]

    def test_marked_increase_with_authorizing_decision_passes(
        self, tmp_path, install_fake_git, write_contract, FakeGit, monkeypatch
    ) -> None:
        write_contract(tmp_path, _ROWS, _rows_yaml(25, marker="  # raise-approved: dec-500 population grew"))
        bodies = {500: "This entry authorizes docs/contracts/contract-population.yaml's grandfathered_max entry."}
        monkeypatch.setattr(_ratchet._marker_guard, "load_decision_bodies", lambda: bodies)
        violations = _ratchet.check_pin_direction(
            "grandfathered_max", tmp_path / _ROWS, 25, base_reader=lambda rel: _rows_yaml(21)
        )
        assert violations == []

    def test_marked_increase_citing_unrelated_decision_fails(self, tmp_path, monkeypatch) -> None:
        write_contract = lambda d, n, t: (d / n).write_text(t, encoding="utf-8")  # noqa: E731
        write_contract(tmp_path, _ROWS, _rows_yaml(25, marker="  # raise-approved: dec-999 unrelated"))
        bodies = {999: "This decision is about something else entirely."}
        monkeypatch.setattr(_ratchet._marker_guard, "load_decision_bodies", lambda: bodies)
        violations = _ratchet.check_pin_direction(
            "grandfathered_max", tmp_path / _ROWS, 25, base_reader=lambda rel: _rows_yaml(21)
        )
        assert violations and "does not authorize" in violations[0]

    def test_decrease_passes(self, tmp_path) -> None:
        violations = _ratchet.check_pin_direction(
            "grandfathered_max", tmp_path / _ROWS, 10, base_reader=lambda rel: _rows_yaml(21)
        )
        assert violations == []

    def test_missing_key_fails(self, tmp_path) -> None:
        (tmp_path / _ROWS).write_text("contract:\n  id: x\n  class: D\n", encoding="utf-8")
        value, errors = _population.validate_ratchet_pin(tmp_path / _ROWS)
        assert value is None
        assert errors and "missing" in errors[0]

    def test_string_value_fails(self, tmp_path) -> None:
        (tmp_path / _ROWS).write_text("ratchet:\n  grandfathered_max: 'twenty'\n", encoding="utf-8")
        value, errors = _population.validate_ratchet_pin(tmp_path / _ROWS)
        assert value is None
        assert errors and any("non-bool int" in e for e in errors)

    def test_bool_value_fails(self, tmp_path) -> None:
        (tmp_path / _ROWS).write_text("ratchet:\n  grandfathered_max: true\n", encoding="utf-8")
        value, errors = _population.validate_ratchet_pin(tmp_path / _ROWS)
        assert value is None
        assert errors and any("non-bool int" in e for e in errors)

    def test_negative_value_fails(self, tmp_path) -> None:
        (tmp_path / _ROWS).write_text("ratchet:\n  grandfathered_max: -1\n", encoding="utf-8")
        value, errors = _population.validate_ratchet_pin(tmp_path / _ROWS)
        assert value is None
        assert errors and any("non-negative" in e for e in errors)

    def test_base_file_absent_skips_direction_comparison(self, tmp_path) -> None:
        violations = _ratchet.check_pin_direction("grandfathered_max", tmp_path / _ROWS, 999999, base_reader=lambda rel: None)
        assert violations == []

    def test_pin_is_read_from_injected_contracts_dir(self, tmp_path) -> None:
        real_default = tmp_path / "not_the_real_root"
        real_default.mkdir()
        write_contract = lambda d, n, t: (d / n).write_text(t, encoding="utf-8")  # noqa: E731
        write_contract(tmp_path, _ROWS, _rows_yaml(21))
        value, errors = _population.validate_ratchet_pin(tmp_path / _ROWS)
        assert value == 21 and errors == []
        # A DIFFERENT directory with no such file must not be silently substituted.
        value2, errors2 = _population.validate_ratchet_pin(real_default / _ROWS)
        assert value2 is None and errors2 == []

    def test_full_gate_end_to_end_unauthorized_increase(self, tmp_path, install_fake_git, write_contract, FakeGit) -> None:
        _tree(tmp_path, write_contract, _rows_yaml(25))
        install_fake_git(
            FakeGit(
                merge_base_rc=0,
                merge_base="BASE0000",
                ls_tree=[],
                show_map={_ROWS_REL: _rows_yaml(21)},
            )
        )
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        assert any("ratchet" in f and "unauthorized" in f for f in failed), failed

    def test_pins_must_equal_live_census(self, tmp_path, install_fake_git, write_contract, FakeGit) -> None:
        """Acceptance criterion 4: the pin-vs-census equality binding runs UNCONDITIONALLY (even
        with the baseline unreachable, install_fake_git's default merge_base_rc=1) -- a pin ABOVE
        its census bucket (stale slack) fails, and equal-value pins pass."""
        # contract-population.yaml itself is Class D + status=ratified + a resolving evaluator,
        # so scanning ONLY this one file yields census.grandfathered == 0 -- a pinned
        # grandfathered_max of 5 must therefore FAIL (5 != 0).
        _tree(tmp_path, write_contract, _rows_yaml(5))
        install_fake_git(FakeGit())
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        assert any("ratchet" in f and "grandfathered_max=5" in f and "does not equal" in f for f in failed), failed

    def test_pins_equal_to_live_census_pass(self, tmp_path, install_fake_git, write_contract, FakeGit) -> None:
        _tree(tmp_path, write_contract, _rows_yaml(0))
        install_fake_git(FakeGit())
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        assert not any("ratchet" in f for f in failed), failed

    def test_pin_vs_census_cascade_suppressed_when_a_contract_is_skipped(
        self, tmp_path, install_fake_git, write_contract, FakeGit, class_d_yaml
    ) -> None:
        """rec-3101: a contract that fails schema/evaluator resolution increments census.skipped
        and its own bucket never increments -- the pin-vs-census equality binding must NOT also
        fire a second, misleading "lower the pin" error on top of the skip failure. The surviving
        message says to fix the skipped contract, never to lower the pin."""
        # grandfathered_max=5 deliberately mismatches the live census (0, per
        # test_pins_must_equal_live_census above) -- WITHOUT the rec-3101 suppression this would
        # ALSO fire a ratchet cascade error alongside the skip.
        _tree(tmp_path, write_contract, _rows_yaml(5))
        write_contract(tmp_path, "broken.yaml", class_d_yaml(contract_id="broken", subject="broken", evaluator=None))
        install_fake_git(FakeGit())
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        assert any("broken.yaml" in f and "schema" in f for f in failed), failed
        assert not any("ratchet" in f and "does not equal" in f for f in failed), failed

    def test_the_gate_refuses_a_lost_pin_and_a_pin_in_the_contract(
        self, tmp_path, install_fake_git, write_contract, FakeGit
    ) -> None:
        base = {"docs/contracts/contract-population.yaml": _population_yaml() + _rows_yaml(0)}
        install_fake_git(FakeGit(merge_base_rc=0, show_map=base))
        write_contract(tmp_path, "contract-population.yaml", _population_yaml())
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        assert len([f for f in failed if "(ratchet)" in f and "the base has this pin" in f]) == 2, failed
        write_contract(tmp_path, "contract-population.yaml", _population_yaml() + _rows_yaml(0))
        failed = []
        validate_contract_drift(failed, contracts_dir=tmp_path)
        assert len([f for f in failed if "(ratchet)" in f and "belongs in the file of path role" in f]) == 2, failed

    def test_an_override_without_rows_never_reads_the_real_rows(
        self, tmp_path, install_fake_git, write_contract, FakeGit, capsys
    ) -> None:
        write_contract(tmp_path, "contract-population.yaml", _population_yaml())
        install_fake_git(FakeGit())
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path)
        assert not any("(ratchet)" in f or "(coverage)" in f for f in failed), failed
        assert "Ratchet: not examined" in capsys.readouterr().out


def test_a_rows_file_change_needs_an_amendment_row(tmp_path, install_fake_git, write_contract, FakeGit) -> None:
    def rows(log: str, *, exempt: str = "a.yaml", active: int = 0) -> str:
        kept = f"amendment_log_retention: {{exempt_files: [{exempt}]}}\n"
        return f"amendment_log:\n{log}{kept}{_rows_yaml(0, status_active_max=active)}"

    def gate(head: str, base: dict[str, str]) -> list[str]:
        (tmp_path / _OWN / _ROWS).write_text(head, encoding="utf-8")
        install_fake_git(FakeGit(merge_base_rc=0, ls_tree=[], show_map=base))
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        return [f for f in failed if f.startswith(f"Contract drift (amendment): {_ROWS_REL}: ")]

    old, new = '  - {date: "2026-12-25", summary: moved}\n', '  - {date: "2026-12-26", summary: b.yaml is exempt too}\n'
    base = {_ROWS_REL: rows(old, active=1)}
    _tree(tmp_path, write_contract, "")
    assert gate(rows(old, active=1) + "# a comment\n", base) == []
    for changed in (rows(old, exempt="b.yaml", active=1), rows(old)):
        (error,) = gate(changed, base)
        assert "no new amendment_log row" in error
    assert gate(rows(new + old, exempt="b.yaml"), base) == []
    assert gate(rows(old, exempt="b.yaml"), {}) == []


def test_a_rows_file_moved_with_its_role_is_held_to_its_base(
    tmp_path, install_fake_git, write_contract, FakeGit, monkeypatch
) -> None:
    old = "ontheloop/elsewhere/population.yaml"
    log = 'amendment_log:\n  - {date: "2026-12-25", summary: moved}\n'
    table = "roots: {instance: instance_root}\nroles:\n  contract_population_rows: "
    base = {ROLES_REL: table + "{root: instance, path: elsewhere/population.yaml, required: true}\n", old: log + _rows_yaml(0)}

    def gate() -> list[str]:
        fake = install_fake_git(FakeGit(merge_base_rc=0, ls_tree=[], show_map=base))
        monkeypatch.setattr(_role_at_ref, "_git", lambda root, *args: fake(["git", *args]))
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        return [f for f in failed if f.startswith(("Contract drift (ratchet)", "Contract drift (amendment)"))]

    _tree(tmp_path, write_contract, log + _rows_yaml(5))
    failed = gate()
    assert any("grandfathered_max: unauthorized increase 0 -> 5" in f for f in failed), failed
    assert any(f.startswith(f"Contract drift (amendment): {_ROWS_REL}: ") and "no new" in f for f in failed), failed
    (tmp_path / _OWN / _ROWS).write_text(log + _rows_yaml(0), encoding="utf-8")
    assert gate() == []
    (tmp_path / _OWN / _ROWS).unlink()
    assert len([f for f in gate() if "the base has this pin" in f]) == 2


def test_an_unreadable_rows_file_is_a_finding(tmp_path, install_fake_git, write_contract, FakeGit, monkeypatch) -> None:
    def gate() -> list[str]:
        install_fake_git(FakeGit(merge_base_rc=0, ls_tree=[], show_map={}))
        failed: list[str] = []
        validate_contract_drift(failed, contracts_dir=tmp_path, rows_path=tmp_path / _OWN / _ROWS)
        return failed

    _tree(tmp_path, write_contract, "amendment_log:\n  - {date: 2026-13-45, summary: s}\n" + _rows_yaml(0))
    assert any(f.startswith(f"Contract drift (coverage): coverage table unreadable: {_ROWS}: ") for f in gate())
    (tmp_path / _OWN / _ROWS).write_text(_rows_yaml(0), encoding="utf-8")

    def refuse(self: Path) -> bytes:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", refuse)
    assert any(f.startswith(f"Contract drift (amendment): {_ROWS_REL}: ") and "Permission denied" in f for f in gate())


@pytest.mark.parametrize(
    "finding",
    [
        "(ratchet): grandfathered_max: unauthorized increase 3 -> 5",
        "(ratchet): status_active_max: unauthorized increase 2 -> 4",
        "(ratchet): ratchet.grandfathered_max=5 does not equal",
        "(ratchet): ratchet.status_active_max=4 does not equal",
        f"(amendment): {_ROWS_REL}: content changed but no new amendment_log row",
    ],
)
def test_the_gate_compares_the_rows_file_it_finds_itself(
    tmp_path, install_fake_git, write_contract, FakeGit, finding: str
) -> None:
    """With no rows_path, the current project's rows file gets every comparison that a passed one gets (rec-7226)."""
    root = make_fixture_project(tmp_path)
    contracts, rows = root / "docs" / "contracts", root / _ROWS_REL
    contracts.mkdir(parents=True)
    rows.parent.mkdir(parents=True)
    write_contract(contracts, "contract-population.yaml", "evaluator_coverage: {}\n")
    rows.write_text(_rows_yaml(5, status_active_max=4), encoding="utf-8")
    base = {"docs/contracts/contract-population.yaml": "", _ROWS_REL: _rows_yaml(3, status_active_max=2)}
    install_fake_git(FakeGit(merge_base_rc=0, show_map=base))
    failed: list[str] = []
    with use_project(root):
        validate_contract_drift(failed)
    assert len([f for f in failed if finding in f]) == 1, failed
