"""run_dependency_checks() tests -- PR1 decomposition sibling of test_scaffold_gates.py (rec-2709 Wave 1)."""

from unittest.mock import patch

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
