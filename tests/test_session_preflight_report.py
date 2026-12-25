"""The preflight report has one home and one writer (scripts/session/preflight_report.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import paths
from scripts.session import preflight_report
from tests.fixtures.project_root import fixture_project  # noqa: F401

_NAME = ".preflight-report.json"


def test_the_report_sits_in_the_clones_own_state(fixture_project: Path) -> None:  # noqa: F811
    assert preflight_report.report_path() == paths.role("logs") / _NAME
    assert preflight_report.report_path().is_relative_to(paths.current().runtime_root)


def test_a_write_replaces_the_report_and_removes_the_old_copy(fixture_project: Path) -> None:  # noqa: F811
    old = fixture_project / "logs" / _NAME
    old.parent.mkdir()
    old.write_text("{}", encoding="utf-8")
    preflight_report.write_report({"run": 1})
    written = preflight_report.write_report({"run": 2})
    assert json.loads(written.read_text(encoding="utf-8")) == {"run": 2}
    assert not old.exists()


def test_a_write_never_creates_the_old_folder(fixture_project: Path) -> None:  # noqa: F811
    preflight_report.write_report({})
    assert not (fixture_project / "logs").exists()


def test_a_failed_write_keeps_the_old_copy(fixture_project: Path) -> None:  # noqa: F811
    old = fixture_project / "logs" / _NAME
    old.parent.mkdir()
    old.write_text("{}", encoding="utf-8")
    preflight_report.report_path().mkdir(parents=True)
    with pytest.raises(OSError):
        preflight_report.write_report({})
    assert old.is_file()


def test_an_old_copy_that_cannot_be_deleted_only_warns(fixture_project: Path, caplog: pytest.LogCaptureFixture) -> None:  # noqa: F811
    (fixture_project / "logs" / _NAME).mkdir(parents=True)
    assert preflight_report.write_report({}).is_file()
    assert "could not delete the old report" in caplog.text
