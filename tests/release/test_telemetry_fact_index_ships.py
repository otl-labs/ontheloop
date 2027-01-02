"""The telemetry fact index ships with the lookup that uses it, and the lookup needs none of this repository's files."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table
from scripts.session import telemetry_facts
from scripts.telemetry_fact_index import project
from tests.fixtures.project_root import fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
PACKAGE = "scripts.telemetry_fact_index"


def test_every_module_of_the_index_ships() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    found = sorted((_common.ROOT / "scripts/telemetry_fact_index").glob("*.py"))
    rows = {path.name: table.resolve(path.relative_to(_common.ROOT).as_posix()) for path in found}
    assert "__init__.py" in rows and len(rows) > 1
    assert {name for name, row in rows.items() if row is None or (row.kind, row.bucket) != ("bucket", "core_engine")} == set()


def test_no_shipped_code_imports_an_index_that_stays_here() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert PACKAGE in side.imports["scripts.session.telemetry_facts"]
    assert f"{PACKAGE}.contracts" in side.imports["scripts.checks.contracts.validate_telemetry_lexicon_tables"]
    assert sorted(edge for edge in side.edges if any(end.startswith(PACKAGE) for end in edge)) == []


def test_in_this_repository_the_release_and_the_tree_give_the_same_rows() -> None:
    assert project(None) == project(REPO) != []


def test_a_project_without_our_files_gets_every_declared_fact(fixture_project: Path) -> None:  # noqa: F811
    assert not (fixture_project / "docs").exists() and not (fixture_project / "tests").exists()
    ours, theirs = ({row.address: row for row in project(root)} for root in (REPO, None))
    undeclared = {address for address, row in ours.items() if row.kind == "metadata_key" and not row.declared}
    assert theirs.keys() == ours.keys() - undeclared
    unwritten = [row for row in theirs.values() if row.kind in ("unproduced", "retired")]
    assert unwritten and [row.address for row in unwritten if row.owner or "owner:" in telemetry_facts.render(row)] == []


def test_the_lookup_answers_there(fixture_project: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    assert telemetry_facts.main(["tool", "input", "digest"]) == 0
    out = capsys.readouterr().out
    assert "telemetry_transcripts.content_sha256[purpose=tool_input]" in out
