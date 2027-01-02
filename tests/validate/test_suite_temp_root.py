"""Both tiers start their big test run under the suite's own temporary root, and no other step sees it (rec-8226)."""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks import registry
from tests.fixtures.subprocess_stubs import _pre_mock_run
from tests.fixtures.validate_module import _validate

_ENV = "PYTEST_DEBUG_TEMPROOT"


@pytest.fixture(autouse=True)
def _own_temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_ENV, raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


def _note(seen: dict[str, str | None], name: str) -> Callable[..., None]:
    def step(*_args: object, **_kwargs: object) -> None:
        seen[name] = os.environ.get(_ENV)

    return step


def test_the_fast_tiers_test_run_has_the_suites_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pre_sequence_stub: Callable[..., list]
) -> None:
    monkeypatch.setattr(sys, "argv", ["validate", "--pre"])
    monkeypatch.setenv("_VALIDATE_DEPTH", "0")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("CI", raising=False)
    seen: dict[str, str | None] = {}
    selection = {"selected": ["tests/test_a.py"], "manifest": {"selected": ["tests/test_a.py"], "full_suite_forced": False}}
    with ExitStack() as stack:
        for context in (
            patch("scripts.checks._common.get_changed_files", return_value=[]),
            patch("scripts.checks._common.run", side_effect=_pre_mock_run),
            patch.object(registry, "pre_sequence", return_value=pre_sequence_stub(checks=())),
            patch("scripts.checks.deps.affected_tests.derive_affected_tests", return_value=selection),
            patch("scripts.checks.deps.affected_tests.emit_manifest"),
            patch("validate.run_lint_checks", side_effect=_note(seen, "before")),
            patch("validate.run_pytest_diff", side_effect=_note(seen, "tests")),
            patch("validate.run_coverage_check", side_effect=_note(seen, "after")),
        ):
            stack.enter_context(context)
        with pytest.raises(SystemExit) as exc_info:
            _validate.main()
    assert exc_info.value.code == 0
    assert seen["tests"] and Path(seen["tests"]).parent == tmp_path
    assert (seen["before"], seen["after"]) == (None, None)


def test_the_full_tiers_test_run_has_the_suites_root(tmp_path: Path) -> None:
    seen: dict[str, str | None] = {}
    steps = [step for step in registry.full_sequence() if step.name == "unit_tests"]
    with (
        patch.object(registry, "full_sequence", return_value=steps),
        patch("scripts.checks._common.invoke_step", side_effect=_note(seen, "tests")),
    ):
        _validate.run_python_checks([])
    assert seen["tests"] and Path(seen["tests"]).parent == tmp_path
    assert _ENV not in os.environ
