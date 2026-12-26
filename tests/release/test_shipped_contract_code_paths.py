"""Which paths in a contract that ships are read as code, and how one with a wildcard is judged (rec-7067)."""

from __future__ import annotations

import pytest
import yaml

from scripts.checks.contracts import release_table
from scripts.release import shipped_contract as sc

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
        ("scripts/*/ours.py", True),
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
