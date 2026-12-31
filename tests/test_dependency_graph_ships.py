"""The import graph ships with the checks that read it, and with no root it graphs the active project (rec-7893)."""

from __future__ import annotations

import json
from pathlib import Path

import scripts.dependency_graph as dg
from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table
from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project

_MODULE = "scripts.dependency_graph"
_FILE = "scripts/dependency_graph.py"


def test_no_release_boundary_import_touches_the_dependency_graph() -> None:
    row = release_table.load(_common.ROOT / release_table.CONTRACT_REL).resolve(_FILE)
    assert row is not None and (row.kind, row.bucket) == ("bucket", "core_engine")
    side = release_import_boundary.read_side(_common.ROOT)
    assert any(_MODULE in targets for targets in side.imports.values())
    assert [edge for edge in sorted(side.edges) if _MODULE in edge] == []


def test_the_shipped_module_finds_and_names_no_place_of_this_repository() -> None:
    loaded = _repo_paths._load(_common.ROOT)
    assert loaded is not None
    table, rows, index = loaded
    text = (_common.ROOT / _FILE).read_text(encoding="utf-8")
    sites = _repo_paths.path_sites(text, index, table) or []
    assert [(s.line, s.literal) for s in _repo_paths._gated(_FILE, sites, rows)] == []
    assert root_sites(text)[0] == []


def test_with_no_root_the_graph_and_its_export_are_the_active_projects(tmp_path: Path) -> None:
    project = make_fixture_project(tmp_path)
    (project / "pyproject.toml").write_text('[tool.mypy]\nfiles = ["lib"]\n', encoding="utf-8")
    (project / "lib").mkdir()
    (project / "lib" / "a.py").write_text("from lib import b\n", encoding="utf-8")
    (project / "lib" / "b.py").write_text("", encoding="utf-8")
    failed: list[str] = []
    with use_project(project):
        assert dg.export_is_committed() is False
        graph = dg.build_graph()
        assert dg._file_to_module(project / "lib" / "a.py") == "lib.a"
        (project / "docs").mkdir()
        (project / "docs" / "dependency-graph.json").write_text(json.dumps(dg.to_export_dict(graph)), encoding="utf-8")
        assert dg.export_is_committed() is True
        dg.check_export_freshness(failed)
        assert failed == []
        (project / "lib" / "c.py").write_text("", encoding="utf-8")
        dg.clear_graph_cache()
        dg.check_export_freshness(failed)
    assert len(failed) == 1 and "export docs/dependency-graph.json is stale" in failed[0]
    assert set(graph) == {"lib.a", "lib.b"} and list(graph.edges) == [("lib.a", "lib.b")]
