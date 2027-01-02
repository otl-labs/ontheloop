"""The graduation machinery ships with the checks that use it, and with no root it works on the active project (rec-7900)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts import verification_graduation as vg
from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table
from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project

from .conftest import _commit_all, _git, _init_repo

_MODULES = ("scripts.verification_graduation", "scripts.verification_checks")
_FILES = tuple(f"{module.replace('.', '/')}.py" for module in _MODULES)


def test_no_release_boundary_import_touches_the_graduation_modules() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    for file in _FILES:
        row = table.resolve(file)
        assert row is not None and (row.kind, row.bucket) == ("bucket", "core_engine"), file
    side = release_import_boundary.read_side(_common.ROOT)
    for module in _MODULES:
        assert any(module in targets for targets in side.imports.values()), module
        assert [edge for edge in sorted(side.edges) if module in edge] == []


@pytest.mark.parametrize("file", _FILES)
def test_the_shipped_modules_name_no_gated_path_and_find_no_root_from_their_own_file(file: str) -> None:
    loaded = _repo_paths._load(_common.ROOT)
    assert loaded is not None
    table, rows, index = loaded
    text = (_common.ROOT / file).read_text(encoding="utf-8")
    sites = _repo_paths.path_sites(text, index, table) or []
    assert [(s.line, s.literal) for s in _repo_paths._gated(file, sites, rows)] == []
    assert root_sites(text)[0] == []


def test_with_no_root_the_loader_and_the_differential_use_the_active_project(tmp_path: Path) -> None:
    _init_repo(tmp_path / "project")
    project = make_fixture_project(tmp_path)
    (project / "seed.txt").write_text("old\n", encoding="utf-8")
    base = _commit_all(project, "base")
    _git(project, ["update-ref", "refs/remotes/origin/main", base])
    (project / "seed.txt").write_text("new\n", encoding="utf-8")
    spec = {"path": "seed.txt", "pattern": "new", "operator": "eq", "count": 1}
    row = {"check_id": "own-check", "primitive_slot": "grep_count", "check_spec": spec}
    with use_project(project):
        shard = vg.shard_path_for("own-check")
        assert shard.is_relative_to(project)
        assert vg.load_entries() == []
        shard.parent.mkdir(parents=True)
        shard.write_text("check_id: own-check\n", encoding="utf-8")
        assert [entry["check_id"] for entry in vg.load_entries()] == ["own-check"]
        head = _commit_all(project, "head")
        assert [entry["check_id"] for entry in vg.entries_at_ref(head) or []] == ["own-check"]
        assert vg.run_differential(row).admitted is True


def test_the_probe_names_a_wrapper_with_the_folder_the_command_names_it_in() -> None:
    expected = {
        "bash -c 'tools/venv-python -m x'": ["bash", "tools/venv-python"],
        "$ROOT/bin/venv-python": ["bin/venv-python"],
        "venv-python a.py": ["venv-python"],
        "./venv-python": ["./venv-python"],
        "../venv-python": ["../venv-python"],
        ".venv/venv-python": [".venv/venv-python"],
        "node@20/venv-python": ["node@20/venv-python"],
        "x=a+b/venv-python": ["a+b/venv-python"],
        "~/venv-python": ["~/venv-python"],
        "bin//venv-python": ["bin//venv-python"],
    }
    assert {command: vg._probed_interpreter_tokens([command]) for command in expected} == expected


def test_the_probe_wording_matches_the_pattern() -> None:
    contract = yaml.safe_load((_common.ROOT / "docs/contracts/verification-registry.yaml").read_text(encoding="utf-8"))
    listed = re.findall(r"every recognised interpreter\s+\(([^;)]+);", contract["governance_notes"])
    assert [names.split(", ") for names in listed] == [list(vg._INTERPRETERS)]
    assert vg._probed_interpreter_tokens([" ".join(vg._INTERPRETERS)]) == list(vg._INTERPRETERS)


def test_the_probe_leaves_the_uncovered_forms_as_documented() -> None:
    expected = {
        "/opt/tools/bin/venv-python -m x": ["bin/venv-python"],
        "./custom-tool -m x": [],
        "tools/venv-python2 -m x": [],
        "pythonic shard push": [],
        "./run.sh": ["sh"],
        "tools/my-python -m x": ["python"],
        "tools/python-wrapper -m x": ["python"],
        "lib/python/run -m x": ["python"],
        "tools/venv-python3 -m x": ["python3"],
        "python3.12 -m x": ["python3"],
        "my dir/venv-python -m x": ["dir/venv-python"],
        "${VENV}/venv-python -m x": ["venv-python"],
    }
    assert {command: vg._probed_interpreter_tokens([command]) for command in expected} == expected
