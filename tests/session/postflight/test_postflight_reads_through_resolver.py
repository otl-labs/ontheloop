"""The scripts/postflight package finds the project through the path resolver (rec-5968)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.paths import ProjectRootNotFound
from scripts.postflight import _common, housekeeping
from scripts.session import postflight as facade
from scripts.session.session_logs import METRICS_LOG_NAME, log_path
from tests.fixtures.project_root import fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    return elsewhere


def test_postflight_package_holds_zero_sites() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    table, rows, index = loaded
    modules = sorted((REPO / "scripts" / "postflight").rglob("*.py"))
    assert modules
    for path in modules:
        rel, text = path.relative_to(REPO).as_posix(), path.read_text(encoding="utf-8")
        assert root_sites(text)[0] == [], rel
        sites = _repo_paths.path_sites(text, index, table)
        assert sites is not None, rel
        assert _repo_paths._gated(rel, sites, rows) == [], rel


def test_deleted_root_constants_absent() -> None:
    for module in (_common, facade):
        for name in ("ROOT", "LOGS_DIR", "ARCHIVE_DIR"):
            assert not hasattr(module, name), f"{module.__name__}.{name}"


def test_run_defaults_to_the_project_root(fixture_project: Path, outside: Path) -> None:  # noqa: F811
    with patch("scripts.postflight._common.subprocess.run", return_value=MagicMock(returncode=0)) as run:
        _common._run(["git", "status"])
        _common._run(["git", "status"], cwd=outside)
    assert [call.kwargs["cwd"] for call in run.call_args_list] == [fixture_project, outside]


def test_logs_and_max_age_follow_the_project(fixture_project: Path, outside: Path) -> None:  # noqa: F811
    log = log_path(METRICS_LOG_NAME)
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({"date": "2020-01-01"}) + "\n", encoding="utf-8")
    (fixture_project / "config").mkdir()
    (fixture_project / "config" / "config.yaml").write_text("telemetry:\n  max_age_days: 45\n", encoding="utf-8")
    assert housekeeping._load_max_age_days() == 45
    assert housekeeping.prune_telemetry_logs()["pruned"] == [METRICS_LOG_NAME]
    assert len(list((fixture_project / "ontheloop" / ".local" / "logs" / "archive").glob("*.jsonl"))) == 1
    assert not (outside / "logs").exists()


def test_run_stops_when_no_project_is_above(outside: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    with patch("scripts.postflight._common.subprocess.run") as run, pytest.raises(ProjectRootNotFound):
        _common._run(["git", "status"])
    run.assert_not_called()


def test_log_housekeeping_reads_the_project_logs(
    fixture_project: Path,  # noqa: F811
    outside: Path,
    capsys: pytest.CaptureFixture,
) -> None:
    clean = MagicMock(returncode=0, stdout="")
    with patch("scripts.postflight._common.subprocess.run", return_value=clean) as run:
        assert housekeeping.run_log_housekeeping() == 0
        assert "No logs/ directory found." in capsys.readouterr().out
        run.assert_not_called()
        (fixture_project / "logs").mkdir()
        assert housekeeping.run_log_housekeeping() == 0
    assert "No uncommitted log files found." in capsys.readouterr().out
    assert run.call_args.kwargs["cwd"] == fixture_project
