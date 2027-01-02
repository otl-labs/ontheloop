"""run_dependency_checks() tests -- PR1 decomposition sibling of test_scaffold_gates.py (rec-2709 Wave 1) --
and the test phase's coverage measurement."""

import sys
from unittest.mock import patch

import pytest

from scripts.checks import registry
from scripts.checks.misc import validate_diff_coverage
from tests.fixtures.subprocess_stubs import _mock_completed
from tests.fixtures.validate_module import _validate


class TestRunDependencyChecks:
    """Coverage-debt payoff -- run_dependency_checks() had no dedicated tests."""

    def test_reports_vulnerabilities_and_outdated_packages(self, capsys) -> None:
        with patch("scripts.checks._common.run") as mock_run:
            mock_run.side_effect = [_mock_completed(1), _mock_completed(0)]
            _validate.run_dependency_checks()
        out = capsys.readouterr().out
        assert "vulnerabilities found" in out
        assert mock_run.call_count == 2

    def test_clean_run_no_vulnerabilities(self, capsys) -> None:
        with patch("scripts.checks._common.run") as mock_run:
            mock_run.side_effect = [_mock_completed(0), _mock_completed(0)]
            _validate.run_dependency_checks()
        assert "vulnerabilities found" not in capsys.readouterr().out

    def test_pip_audit_not_installed(self, capsys) -> None:
        with patch("scripts.checks._common.run", side_effect=[FileNotFoundError(), _mock_completed(0)]):
            _validate.run_dependency_checks()
        assert "pip-audit not installed" in capsys.readouterr().out

    def test_pip_list_outdated_not_installed(self, capsys) -> None:
        with patch("scripts.checks._common.run", side_effect=[_mock_completed(0), FileNotFoundError()]):
            _validate.run_dependency_checks()
        assert "Could not check outdated packages" in capsys.readouterr().out


@pytest.mark.parametrize("red", [False, True])
def test_the_test_phase_measures_after_the_tests(monkeypatch: pytest.MonkeyPatch, pre_sequence_stub, red: bool) -> None:
    """The changed files are measured inside the pytest_diff phase, and told when the selected tests failed."""
    calls: list[object] = []

    def _tests(selected: list[str], failed: list[str]) -> None:
        calls.append("tests")
        failed.extend(["Tests (pytest)"] if red else [])

    monkeypatch.setattr(sys, "argv", ["validate", "--pre"])
    monkeypatch.setenv("_VALIDATE_DEPTH", "0")
    monkeypatch.setenv("CI", "true")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    steps = pre_sequence_stub(scaffolds=("pytest_diff",))
    monkeypatch.setattr(registry, "pre_sequence", lambda: steps)
    monkeypatch.setattr(validate_diff_coverage, "measure_changed_files", lambda *, tests_failed: calls.append(tests_failed))
    with (
        patch("scripts.checks._common.run", return_value=_mock_completed()),
        patch("scripts.checks._common.get_changed_files", return_value=[]),
        patch("scripts.checks._common.get_status_aware_diff", return_value=[]),
        patch("validate.run_pytest_diff", side_effect=_tests),
        pytest.raises(SystemExit) as exit_info,
    ):
        _validate.main()
    assert calls == ["tests", red]
    assert exit_info.value.code == int(red)
