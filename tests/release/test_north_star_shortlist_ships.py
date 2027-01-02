"""The north-star shortlist that the shipped scout input imports ships with it and reads the active project's index."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import north_star_shortlist
from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table
from scripts.north_star_models import load_north_star
from scripts.paths import ENV_VAR, role
from tests.fixtures.project_root import fixture_project  # noqa: F401

MODULE = "scripts.north_star_shortlist"


def test_no_shipped_code_imports_a_shortlist_that_stays_here() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert MODULE in side.imports["scripts.personas.scout_input"]
    assert sorted(edge for edge in side.edges if MODULE in edge) == []


def test_the_shortlist_ships() -> None:
    row = release_table.load(_common.ROOT / release_table.CONTRACT_REL).resolve("scripts/north_star_shortlist.py")
    assert row and (row.kind, row.bucket) == ("bucket", "core_engine")


def test_the_command_reads_the_index_of_the_active_project(
    fixture_project: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    doc = load_north_star().model_copy(deep=True)
    doc.mission.carried_by = [7]
    monkeypatch.setattr(north_star_shortlist, "load_north_star", lambda: doc)
    index = role("decisions_index")
    index.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"number": 7, "live": True, "serves": []}, {"number": 8, "live": True, "serves": ["mission"]}]
    index.write_text(json.dumps({"decisions": rows}), encoding="utf-8")
    assert index.is_relative_to(fixture_project)
    assert north_star_shortlist.main(["mission"]) == 0
    assert json.loads(capsys.readouterr().out)["shortlist"] == [7, 8]


def test_outside_any_project_the_command_says_so_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    assert north_star_shortlist.main(["mission"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("north_star_shortlist: no project root") and err.count("\n") == 1
