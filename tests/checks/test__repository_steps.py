"""The steps and modes only this repository has (scripts/checks/_repository_steps.py), driven through validate.py."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts import aws_identity
from scripts.checks import _common, _range_legs, _repository_steps, _terraform, registry
from scripts.checks.deps import affected_tests
from scripts.checks.typing import validate_mypy_changed
from tests.fixtures.subprocess_stubs import _pre_mock_run
from tests.fixtures.validate_module import _validate

_ROOT = Path(__file__).resolve().parents[2]


def _run_step(monkeypatch: pytest.MonkeyPatch, name: str) -> list[str]:
    monkeypatch.delenv(_common.FULL_TIER_PREV_ENV, raising=False)
    step = next(s for s in registry.full_sequence() if s.name == name)
    monkeypatch.setattr(registry, "full_sequence", lambda: [step])
    failed: list[str] = []
    _validate.run_python_checks(failed)
    return failed


def _run_main(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int | str | None:
    monkeypatch.setattr(sys, "argv", ["validate", *argv])
    monkeypatch.setenv("_VALIDATE_DEPTH", "0")
    monkeypatch.setenv("CI", "true")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    with patch("scripts.checks._common.run", side_effect=_pre_mock_run), pytest.raises(SystemExit) as exc:
        _validate.main()
    return exc.value.code


class TestFullTierSteps:
    def test_every_scaffold_step_of_the_full_tier_has_one_body(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(_common.FULL_TIER_PREV_ENV, raising=False)
        scaffolds = [s for s in registry.full_sequence() if s.kind != "check"]
        monkeypatch.setattr(registry, "full_sequence", lambda: scaffolds)
        ran: list[str] = []
        monkeypatch.setattr(_validate.validation_result, "run_scaffold", lambda name, failed, fn: ran.append(name))
        failed: list[str] = []
        _validate.run_python_checks(failed)
        assert failed == [] and ran == [s.name for s in scaffolds]
        assert set(_repository_steps.STEPS) == {"terraform_checks", "ensure_fresh_dq"} <= set(ran)

    def test_terraform_checks_reaches_the_try_check_and_the_drift_plan(self, monkeypatch: pytest.MonkeyPatch) -> None:
        commands: list[list[str]] = []

        def run(cmd: list[str], **_: object) -> MagicMock:
            commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        try_check = MagicMock()
        monkeypatch.setattr(_terraform, "validate_terraform_try", try_check)
        monkeypatch.setattr(_terraform.shutil, "which", lambda _: "/usr/bin/terraform")
        monkeypatch.setattr(_common, "run", run)
        assert _run_step(monkeypatch, "terraform_checks") == []
        try_check.assert_called_once()
        assert any("-detailed-exitcode" in cmd for cmd in commands)

    def test_ensure_fresh_dq_starts_the_runner(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        commands: list[list[str]] = []

        def run(cmd: list[str], **_: object) -> MagicMock:
            commands.append(cmd)
            return MagicMock(returncode=1)

        monkeypatch.setattr(_common, "ROOT", tmp_path)
        monkeypatch.setattr(_common, "run", run)
        monkeypatch.setattr(aws_identity, "probe_credentials", lambda: None)
        assert _run_step(monkeypatch, "ensure_fresh_dq") == ["Data quality runner"]
        assert commands == [[_common.PYTHON, "-m", "scripts.data_quality_runner"]]


class TestEarlyReads:
    @pytest.mark.parametrize("waiting", [True, False])
    def test_a_waiting_type_check_starts_before_the_first_check(self, monkeypatch: pytest.MonkeyPatch, waiting: bool) -> None:
        order: list[str] = []
        monkeypatch.setattr(validate_mypy_changed, "start_early", lambda: order.append("early start"))
        names = ["lint", "pytest_diff", "validate_ports_contract", "validate_iam_policy_size"]
        if waiting:
            names.append("validate_mypy_changed")
        by_name = {step.name: step for step in registry.pre_sequence()}
        steps = [by_name[name] for name in names]
        for step in _repository_steps.with_early_reads(steps):
            order.append(step.name)
        expected = list(names)
        if waiting:
            expected.insert(expected.index("validate_ports_contract"), "early start")
        assert order == expected

    @pytest.mark.parametrize("case", ["check in the sequence", "check not in the sequence", "no repository steps"])
    def test_the_type_check_starts_after_the_tests_and_before_the_first_check(
        self, monkeypatch: pytest.MonkeyPatch, case: str
    ) -> None:
        order: list[str] = []
        steps = [
            s for s in registry.pre_sequence() if case != "check not in the sequence" or s.name != "validate_mypy_changed"
        ]
        monkeypatch.setattr(registry, "pre_sequence", lambda: steps)
        monkeypatch.setattr(validate_mypy_changed, "start_early", lambda: order.append("early start"))
        monkeypatch.setattr(affected_tests, "derive_affected_tests", lambda *a, **k: {"selected": [], "manifest": {}})
        monkeypatch.setattr(affected_tests, "emit_manifest", lambda manifest: None)
        monkeypatch.setattr(_validate, "_should_run_in_pre", lambda *a: True)
        monkeypatch.setattr(_validate, "_dispatch_check", lambda name, failed: order.append(name))
        monkeypatch.setattr(_validate.validation_result, "run_scaffold", lambda name, failed, fn: order.append(name))
        if case == "no repository steps":
            monkeypatch.setattr(_validate, "_REPOSITORY_STEPS", "scripts.checks._no_such_module")
        assert _run_main(monkeypatch, "--pre") == 0
        expected = [step.name for step in steps]
        if case == "check in the sequence":
            first_check = next(step.name for step in steps if step.kind == "check")
            assert expected.index("pytest_diff") < expected.index(first_check)
            expected.insert(expected.index(first_check), "early start")
        assert order == expected


class TestModes:
    def test_terraform_only_runs_the_creds_free_gate_and_fails_on_its_label(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cleared = MagicMock()
        monkeypatch.setattr(_validate.validation_result, "clear", cleared)
        monkeypatch.setattr(_terraform, "run_terraform_creds_free", lambda failed: failed.append("terraform label"))
        assert _run_main(monkeypatch, "--terraform-only") == 1
        out = capsys.readouterr().out
        assert "=== Validation Summary (scope: terraform-only) ===" in out and "  - terraform label" in out
        cleared.assert_not_called()

    def test_terraform_only_passes(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        monkeypatch.setattr(_terraform, "run_terraform_creds_free", lambda failed: None)
        assert _run_main(monkeypatch, "--terraform-only") == 0
        assert "All checks passed." in capsys.readouterr().out


class TestLoading:
    def test_a_tree_without_the_module_has_no_such_mode_and_fails_the_steps_it_names(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(_validate, "_REPOSITORY_STEPS", "scripts.checks._no_such_module")
        assert _run_step(monkeypatch, "terraform_checks") == [
            "[terraform_checks] the full tier names this step and nothing defines it"
        ]
        assert _run_main(monkeypatch, "--terraform-only") == 2
        assert "unrecognized arguments: --terraform-only" in capsys.readouterr().err

    def test_a_module_that_fails_to_import_is_never_read_as_absent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(name: str) -> None:
            raise ModuleNotFoundError("No module named 'other'", name="other")

        monkeypatch.setattr(_validate.importlib, "import_module", broken)
        with pytest.raises(ModuleNotFoundError, match="other"):
            _run_step(monkeypatch, "terraform_checks")

    def test_the_full_tier_gets_its_per_commit_legs_from_here(self, monkeypatch: pytest.MonkeyPatch) -> None:
        injected: list[object] = []
        monkeypatch.setattr(_validate.validation_result, "enable_range_legs", injected.append)
        failed: list[str] = []
        _validate._enable_range_legs(failed)
        assert injected == [_range_legs.wrap] and failed == []
        monkeypatch.setattr(_validate, "_REPOSITORY_STEPS", "scripts.checks._no_such_module")
        _validate._enable_range_legs(failed)
        assert len(injected) == 1 and failed == ["[range legs] load failed"]

    def test_the_runner_loads_without_the_heavy_dependencies(self) -> None:
        code = (
            "import sys; sys.modules.update(dict.fromkeys(['boto3', 'botocore', 'networkx'])); "
            "from scripts import validate; from scripts.checks import _data_quality, _terraform; "
            "print(sorted(validate._repository_steps().STEPS))"
        )
        done = subprocess.run([sys.executable, "-c", code], cwd=_ROOT, capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip() == "['ensure_fresh_dq', 'terraform_checks']"
