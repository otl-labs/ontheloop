"""A deleted module selects the tests of the source files that still name it in a string (rec-7994)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks.deps import affected_tests as at
from tests.fixtures.affected_tests_helpers import write_file as _write
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths

GONE = "scripts/checks/old_check.py"
RULES = "src/rules.py"
RULES_TEST = "tests/test_reads_rules.py"


@pytest.fixture(autouse=True)
def _project(tmp_path: Path) -> None:
    declare_source_roots(tmp_path)
    declare_testpaths(tmp_path, "tests")
    _write(tmp_path, RULES_TEST, "from src.rules import RULES\n\n\ndef test_x():\n    assert RULES\n")


def _derive(tmp_path: Path, *entries: tuple[str, str], cap: int = at.CAP) -> dict:
    with patch("scripts.test_coverage_checker.ROOT", tmp_path):
        return at.derive_affected_tests(list(entries), repo_root=tmp_path, cap=cap)


def test_a_deleted_module_selects_the_tests_of_files_that_still_name_it(tmp_path: Path) -> None:
    _write(tmp_path, RULES, 'RULES = ("gate:old_check", "check_failure")\n')
    _write(tmp_path, "tests/test_rules.py", "def test_mirror():\n    assert True\n")
    _write(tmp_path, "tests/test_unrelated.py", "def test_y():\n    assert True\n")

    result = _derive(tmp_path, ("D", GONE))

    assert result["selected"] == [RULES_TEST, "tests/test_rules.py"]
    assert set(result["manifest"]["provenance"].values()) == {"deleted_name"}
    assert result["manifest"]["channels"]["deleted_name"] == 2


@pytest.mark.parametrize(
    "line",
    [
        'RULES = "old_check"',
        'RULES = {"scripts.checks.old_check": 1}',
        'RULES = "scripts/checks/old_check.py"',
        'N = 1\nRULES = f"gate:old_check:{N}"',
        'RULES = """a\nold_check\nb"""',
        'RULES = "a\\nold_check"',
        'RULES = "gate:old_" "check"',
        '\ufeffRULES = "old_check"',
    ],
)
def test_the_name_counts_as_a_whole_word_of_any_string(tmp_path: Path, line: str) -> None:
    _write(tmp_path, RULES, line + "\n")
    assert RULES_TEST in _derive(tmp_path, ("D", GONE))["selected"]


@pytest.mark.parametrize(
    "line",
    [
        'RULES = "my_old_check"',
        'RULES = "old_checks"',
        "RULES = 1  # old_check",
        '"""Once ran old_check."""\n\nRULES = 1',
        "old_check = RULES = 1",
        'RULES = ("old_check"',
    ],
)
def test_a_longer_word_a_comment_a_docstring_or_an_unreadable_file_does_not_count(tmp_path: Path, line: str) -> None:
    _write(tmp_path, RULES, line + "\n")
    assert _derive(tmp_path, ("D", GONE))["manifest"]["channels"]["deleted_name"] == 0


@pytest.mark.parametrize(
    ("status", "path"),
    [
        ("M", GONE),
        ("D", "scripts/checks/report.py"),
        ("D", "scripts/checks/__init__.py"),
        ("D", "tests/old_check.py"),
        ("D", "docs/old_check.md"),
        ("D", "old_check.py"),
    ],
)
def test_only_a_deleted_source_module_with_an_underscore_in_its_name_counts(tmp_path: Path, status: str, path: str) -> None:
    _write(tmp_path, RULES, 'RULES = ("old_check", "report", "__init__")\n')
    if status == "M":
        _write(tmp_path, path, "X = 1\n")
    assert _derive(tmp_path, (status, path))["manifest"]["channels"]["deleted_name"] == 0


@pytest.mark.parametrize("home", ["scripts/moved/old_check.py", "scripts/checks/old_check/__init__.py"])
def test_a_module_that_moved_or_became_a_package_does_not_count(tmp_path: Path, home: str) -> None:
    _write(tmp_path, RULES, 'RULES = "old_check"\n')
    _write(tmp_path, home, "X = 1\n")
    assert _derive(tmp_path, ("D", GONE), ("A", home))["manifest"]["channels"]["deleted_name"] == 0


def test_the_hits_defer_no_test_that_ran_without_them(tmp_path: Path) -> None:
    _write(tmp_path, RULES, 'RULES = "nothing"\n')
    _write(tmp_path, "scripts/base.py", "X = 1\n")
    _write(tmp_path, "scripts/mid.py", "from scripts.base import X\n")
    _write(tmp_path, "scripts/far.py", "from scripts.mid import X\n")
    _write(tmp_path, "tests/test_mid.py", "from scripts.mid import X\n")
    _write(tmp_path, "tests/test_far.py", "from scripts.far import X\n")
    before = _derive(tmp_path, ("D", GONE), ("M", "scripts/base.py"), cap=1)

    _write(tmp_path, RULES, 'RULES = "old_check"\n')
    after = _derive(tmp_path, ("D", GONE), ("M", "scripts/base.py"), cap=1)

    assert set(after["selected"]) == set(before["selected"]) | {RULES_TEST}
    assert after["manifest"]["deferred"] == before["manifest"]["deferred"]
