"""Which paths in a contract that ships are read as code, and how one with a wildcard is judged (rec-7067)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts import release_table
from scripts.release import shipped_contract as sc
from tests.fixtures.contract_project import contract_project
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths

TABLE = """
directories: {scripts/: core_engine, scripts/data/: repository_only, tests/: repository_only}
files: {scripts/a/our_x.py: repository_only, scripts/a/b/ours.py: repository_only, scripts/a/kit_x.py: core_engine}
"""


@pytest.mark.parametrize(
    ("path", "ships"),
    [
        ("tests/**.py", False),
        ("tests/{area}/test_{name}.py", False),
        ("scripts/data*/x.py", False),
        ("scripts/a/our_*.py", False),
        ("scripts/**/ours.py", False),
        ("scripts/a/b/**/ours.py", False),
        ("scripts/**ours.py", False),
        ("scripts/<area>/b/ours.py", True),
        ("scripts/a*/ours.py", True),
        ("scripts/a/new_*.py", True),
    ],
)
def test_a_wildcard_is_judged_by_its_folder_and_by_each_file_row_it_matches(path: str, ships: bool) -> None:
    found = sc.own_names(yaml.safe_dump({"a": f"see {path}, and tests/** or scripts/<x>/"}), release_table.loads(TABLE))
    assert found == ([] if ships else [f"a names code that does not ship ({path})"])


def test_a_wildcard_matching_a_shipping_file_row_is_accepted() -> None:
    table = release_table.loads(TABLE)
    assert sc.own_names("a: see scripts/a/kit_*.py\n", table) == []
    assert sc.own_names("a: see scripts/a/*_x.py\n", table) == ["a names code that does not ship (scripts/a/*_x.py)"]


@pytest.mark.parametrize("folder", ["/usr/", "~/", "../", "a/./", "$ROOT/sub/", "a/{name}/", ".claude/skills/a/"])
def test_a_folder_of_the_same_name_elsewhere_is_not_read(folder: str) -> None:
    assert sc.own_names(yaml.safe_dump({"a": f"run {folder}tests/run.py"}), release_table.loads(TABLE)) == []


REACHED = """
directories: {scripts/: core_engine, scripts/data/: repository_only, scripts/kit/ours/deep/: repository_only}
files: {}
"""


@pytest.mark.parametrize(
    ("path", "ships"),
    [
        ("scripts/*/ours.py", False),
        ("scripts/*/x/y.py", False),
        ("scripts/da*/x.py", False),
        ("scripts/da*", False),
        ("scripts/**/x.py", False),
        ("scripts/**x.py", False),
        ("scripts/{area}/**/x.py", False),
        ("scripts/kit/*/deep/x.py", False),
        ("scripts/kit/*/x.py", True),
        ("scripts/kit/ours/*.py", True),
        ("scripts/da*.py", True),
        ("scripts/{area}/x.py", True),
        ("scripts//data/x.py", False),
        ("scripts/./data/*.py", False),
        ("scripts//kit/x.py", True),
    ],
)
def test_a_wildcard_reaching_a_folder_that_does_not_ship_is_refused(path: str, ships: bool) -> None:
    found = sc.own_names(yaml.safe_dump({"a": f"see {path}"}), release_table.loads(REACHED))
    assert found == ([] if ships else [f"a names code that does not ship ({path})"])


def test_code_is_looked_for_in_every_declared_test_root(tmp_path: Path) -> None:
    project, _ = contract_project(tmp_path, {"a.yaml": "release_schema_defaults"}, {})
    declare_source_roots(project.project_root, "packages/kit/src")
    table = release_table.loads("directories: {checks/: repository_only, packages/: repository_only}\nfiles: {}\n")
    with pytest.raises(sc.NotShippable, match="^code names cannot be judged: .*testpaths"):
        sc.own_names("a: x\n", table, project)
    declare_testpaths(project.project_root, "packages/kit/checks")
    said = "a names code that does not ship ({})"
    nested = "a: packages/kit/checks/test_x.py, tests/test_y.py, checks.test_x and .gitignore\n"
    assert sc.own_names(nested, table, project) == [said.format("packages/kit/checks/test_x.py")]


def test_a_test_root_is_read_as_a_dotted_name_too(tmp_path: Path) -> None:
    project, _ = contract_project(tmp_path, {"a.yaml": "release_schema_defaults"}, {})
    declare_source_roots(project.project_root)
    declare_testpaths(project.project_root, "checks")
    table = release_table.loads("directories: {checks/: repository_only}\nfiles: {}\n")
    found = sc.own_names("a: checks/test_x.py, checks.test_x and tests/test_y.py\n", table, project)
    assert found == [f"a names code that does not ship ({name})" for name in ("checks/test_x.py", "checks.test_x")]
