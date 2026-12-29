"""The one list of first-party source packages (rec-6814)."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from scripts import test_coverage_checker
from scripts.checks import _common
from scripts.checks import _source_roots as sr
from tests.fixtures.declared_testpaths import declare_source_roots

NESTED = "packages/x/src/pkg"
ROOTS = (sr.SourceRoot("scripts"), sr.SourceRoot(NESTED))


@pytest.mark.parametrize(
    ("text", "state", "said"),
    [
        ("[tool.mypy]\n", "undeclared", "is not declared"),
        ("[tool]\nmypy = 3\n", "undeclared", "is not declared"),
        ("not toml [[", "invalid", "does not parse"),
        ("[tool.mypy]\nfiles = []\n", "invalid", "non-empty list"),
        ('[tool.mypy]\nfiles = "src"\n', "invalid", "non-empty list"),
        ("[tool.mypy]\nfiles = [3]\n", "invalid", "not a string"),
        ('[tool.mypy]\nfiles = ["packages/on-the-loop"]\n', "invalid", "import name"),
        ('[tool.mypy]\nfiles = ["a/pkg", "b/pkg"]\n', "invalid", "one import name"),
        ('[tool.mypy]\nfiles = ["./src/", "packages/x/src/pkg"]\n', "declared", ""),
    ],
)
def test_states(text: str, state: str, said: str) -> None:
    result = sr.source_roots_from_pyproject_text(text)
    assert result.state == state and said in result.reason
    assert [r.directory for r in result.roots] == (["src", NESTED] if state == "declared" else [])


def test_a_missing_or_unreadable_file_is_never_an_empty_list(tmp_path: Path) -> None:
    with pytest.raises(sr.SourceRootsError, match="no pyproject.toml"):
        sr.require_source_roots(tmp_path)
    (tmp_path / "pyproject.toml").mkdir()
    assert sr.declared_source_roots(tmp_path).state == "invalid"
    link = tmp_path / "link"
    (tmp_path / "real").mkdir()
    link.symlink_to(tmp_path / "real")
    text = '[tool.mypy]\nfiles = ["link"]\n'
    assert "symlink" in sr.source_roots_from_pyproject_text(text, tmp_path).reason


def test_names_paths_and_import_bases() -> None:
    assert [(r.name, r.base) for r in ROOTS] == [("scripts", "."), ("pkg", "packages/x/src")]
    assert sr.prefixes(ROOTS) == ("scripts/", f"{NESTED}/")
    assert sr.path_to_module(f"{NESTED}/a/b.py", ROOTS) == "pkg.a.b"
    assert sr.path_to_module("scripts/a/__init__.py", ROOTS) == "scripts.a"
    assert sr.path_to_module("docs/a.py", ROOTS) is None and sr.path_to_module("scripts/a.txt", ROOTS) is None
    assert sr.module_stem("pkg.a.b", ROOTS) == f"{NESTED}/a/b"
    assert sr.module_stem("pkg", ROOTS) == NESTED and sr.module_stem("other.a", ROOTS) == "other/a"
    root = Path("/r")
    assert sr.import_bases(root, ROOTS) == ["/r", "/r/packages/x/src"]


def test_import_env_puts_the_roots_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MYPYPATH", "/own")
    env = sr.import_env(Path("/r"), ROOTS, "MYPYPATH")
    assert env["MYPYPATH"].split(os.pathsep) == ["/r", "/r/packages/x/src", "/own"]


def test_files_on_disk(tmp_path: Path) -> None:
    declare_source_roots(tmp_path, "scripts", NESTED)
    for rel in ("scripts/a.py", f"{NESTED}/__init__.py", f"{NESTED}/b.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("", encoding="utf-8")
    assert sr.require_source_roots(tmp_path) == ROOTS
    assert sr.source_dirs(tmp_path) == ("scripts", NESTED) and sr.source_dirs(tmp_path, skip=("scripts",)) == (NESTED,)
    names = [p.relative_to(tmp_path).as_posix() for p in sr.python_files(tmp_path)]
    assert names == ["scripts/a.py", f"{NESTED}/__init__.py", f"{NESTED}/b.py"]
    assert sr.resolve_module("pkg", tmp_path, ROOTS) == tmp_path / NESTED / "__init__.py"
    assert sr.resolve_module("pkg.b", tmp_path, ROOTS) == tmp_path / NESTED / "b.py"
    assert sr.resolve_module("pkg.gone", tmp_path, ROOTS) is None


_FIXED_PAIR = re.compile(
    r"""\b(?:scripts|src)/{0,2}["'`]?(?:\s*[|+,&/]\s*|\s+(?:and|or|nor)\s+|\s+)["'`]?(?:scripts|src)(?:/(?!\w)|\b(?!/))"""
)


@pytest.mark.parametrize(
    "text", ["scripts/ or src/", "src/scripts .py", "src//scripts", "src/|scripts/|tests/", "scripts/ src/ argv"]
)
def test_the_fixed_pair_is_recognised(text: str) -> None:
    assert _FIXED_PAIR.search(text)


@pytest.mark.parametrize("text", ["src/lambdas/x.py and scripts/ci", "scripts/checks", "the declared source roots"])
def test_a_named_folder_is_no_fixed_pair(text: str) -> None:
    assert not _FIXED_PAIR.search(text)


def test_readers_of_the_declared_roots_do_not_name_a_fixed_pair() -> None:
    readers = [p for p in sr.python_files(_common.ROOT) if "_source_roots import" in p.read_text(encoding="utf-8")]
    assert len(readers) > 15
    named = [
        f"{p.relative_to(_common.ROOT)}:{n}"
        for p in readers
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if _FIXED_PAIR.search(line)
    ]
    assert named == [], "say the declared source roots (pyproject.toml [tool.mypy] files); a fixed pair leaves a root out"


def test_a_path_outside_the_source_roots_skips_with_both_reasons() -> None:
    assert test_coverage_checker.check_test_file_exists(_common.ROOT / "setup.py") == (
        True,
        "skipped: outside the source roots, or no test home is mapped",
    )


def test_tree_env_puts_only_the_tree_s_own_package_folders_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONPATH", "/own")
    assert sr.tree_env(tmp_path)["PYTHONPATH"] == "/own"
    (tmp_path / "packages/x/src/x").mkdir(parents=True)
    (tmp_path / "scripts").mkdir()
    declare_source_roots(tmp_path, "scripts", "packages/x/src/x")
    assert sr.tree_env(tmp_path)["PYTHONPATH"].split(os.pathsep) == [str(tmp_path / "packages/x/src"), "/own"]
    (tmp_path / "pyproject.toml").write_text("[tool.mypy\n", encoding="utf-8")
    assert sr.declared_source_roots(tmp_path).state == "invalid"
    assert sr.tree_env(tmp_path)["PYTHONPATH"] == "/own"
