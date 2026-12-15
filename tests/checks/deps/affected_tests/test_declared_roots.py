"""Declared test roots inside derive_affected_tests: the base read, the union and the loud fallback (rec-6025)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.checks._testpaths import TestRootsError
from scripts.checks.deps import affected_tests as at
from tests.fixtures.declared_testpaths import declare_testpaths


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True, encoding="utf-8")


def _repo(root: Path, pyproject: str | None) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    if pyproject is not None:
        (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    (root / "a.txt").write_text("a\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_default_edited_test_uses_pytests_basename_patterns() -> None:
    assert at._default_edited_test("x/test_a.py")
    assert at._default_edited_test("x/a_test.py")
    assert not at._default_edited_test("x/helper.py")
    assert not at._default_edited_test("x/test_a.txt")


def test_git_text_raises_on_a_git_failure(tmp_path: Path) -> None:
    with pytest.raises(TestRootsError):
        at._git_text(tmp_path, "rev-parse", "--verify", "nothere")


def test_base_roots_cover_every_base_state(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    _repo(tmp_path, '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    assert at._base_roots(tmp_path) == ("tests",)
    absent = tmp_path / "absent"
    absent.mkdir()
    _repo(absent, None)
    assert at._base_roots(absent) == ()
    invalid = tmp_path / "invalid"
    invalid.mkdir()
    _repo(invalid, "not [[ toml")
    with pytest.raises(TestRootsError):
        at._base_roots(invalid)
    bare = tmp_path / "bare"
    bare.mkdir()
    _git(bare, "init", "-q")
    with pytest.raises(TestRootsError):
        at._base_roots(bare)


def test_resolve_roots_takes_head_roots_unless_pyproject_is_in_the_diff(tmp_path: Path) -> None:
    declare_testpaths(tmp_path, "tests")
    assert at._resolve_roots(tmp_path, [("M", "x.py")]) == ("tests",)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(TestRootsError):
        at._resolve_roots(empty, [("M", "x.py")])


def test_resolve_roots_unions_head_and_base_roots_on_a_pyproject_diff(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "other").mkdir()
    _repo(tmp_path, '[tool.pytest.ini_options]\ntestpaths = ["tests", "other"]\n')
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n', encoding="utf-8")
    assert at._resolve_roots(tmp_path, [("M", "pyproject.toml")]) == ("other", "tests")


def test_all_test_modules_lists_every_module_under_every_root(tmp_path: Path) -> None:
    declare_testpaths(tmp_path, "a", "b")
    (tmp_path / "a" / "test_x.py").write_text("", encoding="utf-8")
    (tmp_path / "b" / "sub").mkdir()
    (tmp_path / "b" / "sub" / "test_y.py").write_text("", encoding="utf-8")
    (tmp_path / "b" / "__pycache__").mkdir()
    (tmp_path / "b" / "__pycache__" / "test_z.py").write_text("", encoding="utf-8")
    assert at._all_test_modules(tmp_path, ("a", "b")) == {"a/test_x.py", "b/sub/test_y.py"}


def test_undeclared_roots_take_the_loud_fallback_with_the_default_edited_set(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "a_test.py").write_text("", encoding="utf-8")
    result = at.derive_affected_tests([("M", "x/a_test.py"), ("M", "x/helper.py")], repo_root=tmp_path)
    assert result["selected"] == ["x/a_test.py"]
    assert result["manifest"]["fallback"] is True
    assert "testpaths" in result["manifest"]["fallback_reason"]
    assert result["manifest"]["full_suite_forced"] is False
    assert at.derive_affected_tests([], repo_root=tmp_path)["selected"] == []


def test_a_declared_root_conftest_forces_every_root(tmp_path: Path) -> None:
    declare_testpaths(tmp_path, "a", "b")
    (tmp_path / "a" / "conftest.py").write_text("", encoding="utf-8")
    (tmp_path / "b" / "test_b.py").write_text("def test_b():\n    assert True\n", encoding="utf-8")
    result = at.derive_affected_tests([("M", "a/conftest.py")], repo_root=tmp_path)
    assert result["manifest"]["full_suite_forced"] is True
    assert "b/test_b.py" in result["selected"]
