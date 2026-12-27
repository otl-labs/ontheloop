"""Mirror of scripts/checks/hygiene/validate_first_party_packages.py (Decision 292 cl.2, cl.3, cl.6; rec-5790)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.checks import _common, registry
from scripts.checks._source_roots import SourceRoot, require_source_roots
from scripts.checks.hygiene import validate_first_party_packages as mod
from scripts.checks.hygiene.validate_first_party_packages import (
    PARTIAL_LIST_EXEMPT,
    partial_root_lists,
    validate_first_party_packages,
)
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths

BUILD_INIT = "packages/ontheloop-py/src/ontheloop/__init__.py"
NAMES = {"scripts", "src", "tests"}


def _run(paths: list[str], links: list[str] | None = None, names: set[str] | None = None, root: Path | None = None):
    failed: list[str] = []
    validate_first_party_packages(failed, paths=[BUILD_INIT, *paths], links=links or [], root_names=names or NAMES, root=root)
    return failed


def _tmp_root(tmp_path: Path) -> Path:
    return tmp_path / "empty-root"


def test_new_root_package_and_python_under_instance_root_fail(tmp_path: Path) -> None:
    failed = _run(["scripts/ok.py", "newpkg/__init__.py", "ontheloop/hook.py"], root=_tmp_root(tmp_path))
    text = "\n".join(failed)
    assert "newpkg/__init__.py" in text
    assert "ontheloop/hook.py" in text
    assert not _run(["scripts/ok.py", "ontheloop/README.md"], root=_tmp_root(tmp_path))


def test_root_namespace_directory_fails(tmp_path: Path) -> None:
    assert "tools/x.py" in "\n".join(_run(["tools/x.py"], root=_tmp_root(tmp_path)))


def test_the_fix_for_an_unlisted_name_points_at_the_declaration(tmp_path: Path) -> None:
    (message,) = _run(["newpkg/__init__.py"], root=_tmp_root(tmp_path))
    assert "pyproject.toml [tool.mypy] files and .importlinter root_packages" in message


def test_root_module_file_fails(tmp_path: Path) -> None:
    text = "\n".join(_run(["helper.py", "extra.pth"], root=_tmp_root(tmp_path)))
    assert "helper.py" in text
    assert "extra.pth" in text


def test_root_symlink_or_submodule_fails(tmp_path: Path) -> None:
    root = _tmp_root(tmp_path)
    text = "\n".join(_run([], links=["newpkg", "vendored"], root=root))
    assert "newpkg" in text
    assert "vendored" in text
    assert not _run([], links=[".claude/x", "config/x.yaml", "scripts/link"], root=root)


def test_non_identifier_paths_name_nothing(tmp_path: Path) -> None:
    paths = [".claude/hooks/x.py", "packages/ontheloop-py/pyproject.toml", "docs/a-b/x.py"]
    assert not _run(paths, root=_tmp_root(tmp_path))


def test_build_root_second_name_fails(tmp_path: Path) -> None:
    root = _tmp_root(tmp_path)
    text = "\n".join(_run(["packages/ontheloop-py/src/extra/__init__.py", "packages/ontheloop-py/src/helper.py"], root=root))
    assert "src/extra/__init__.py" in text
    assert "src/helper.py" in text


def test_build_package_must_be_regular(tmp_path: Path) -> None:
    failed: list[str] = []
    validate_first_party_packages(
        failed, paths=["packages/ontheloop-py/src/ontheloop/mod.py"], links=[], root_names=NAMES, root=_tmp_root(tmp_path)
    )
    assert any("not regular" in f for f in failed)


def test_instance_root_python_suffixes_fail(tmp_path: Path, monkeypatch) -> None:
    root = _tmp_root(tmp_path)
    for suffix in mod.INSTANCE_BANNED:
        assert f"ontheloop/x{suffix}" in "\n".join(_run([f"ontheloop/x{suffix}"], root=root))
    assert "ontheloop/py.typed" in "\n".join(_run(["ontheloop/py.typed"], root=root))
    assert not _run(["ontheloop/README.md", "ontheloop/.gitignore"], root=root)
    (tmp_path / "unreadable" / "ontheloop").mkdir(parents=True)

    def boom(path):
        raise PermissionError("denied")

    monkeypatch.setattr(mod.os, "scandir", boom)
    assert "unreadable" in "\n".join(_run([], root=tmp_path / "unreadable"))


def test_second_ontheloop_fails(tmp_path: Path) -> None:
    root = _tmp_root(tmp_path)
    text = "\n".join(_run(["src/ontheloop/__init__.py", "scripts/x/ontheloop.py"], root=root))
    assert "src/ontheloop/__init__.py" in text
    assert "scripts/x/ontheloop.py" in text
    assert not _run(["tests/fixtures/p/ontheloop/README.md"], root=root)


def test_root_names_follow_importlinter_and_testpaths(tmp_path: Path) -> None:
    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_packages =\n    scripts\n    newpkg\n", encoding="utf-8")
    declare_testpaths(tmp_path, "suite/unit")
    declare_source_roots(tmp_path, "scripts", "newpkg")
    for name in ("scripts", "newpkg"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("", encoding="utf-8")

    def go(paths: list[str]) -> list[str]:
        failed: list[str] = []
        validate_first_party_packages(failed, paths=[BUILD_INIT, *paths], links=[], root=tmp_path)
        return failed

    assert not go(["newpkg/__init__.py", "suite/test_a.py"])
    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_packages =\n    scripts\n", encoding="utf-8")
    assert "newpkg/__init__.py" in "\n".join(go(["newpkg/__init__.py"]))
    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_packages =\n    scripts\n    ontheloop\n", encoding="utf-8")
    assert "ontheloop/__init__.py" in "\n".join(go(["ontheloop/__init__.py"]))
    (tmp_path / ".importlinter").write_text("not an ini [[", encoding="utf-8")
    assert len(go(["scripts/a.py"])) == 1


def test_testpaths_with_no_existing_root_fails_loudly(tmp_path: Path) -> None:
    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_packages =\n    scripts\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["suite/unit"]\n', encoding="utf-8")
    failed: list[str] = []
    validate_first_party_packages(failed, paths=[BUILD_INIT], links=[], root=tmp_path)
    assert len(failed) == 1
    assert "cannot read" in failed[0]
    assert "no existing directory" in failed[0]
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    failed = []
    validate_first_party_packages(failed, paths=[BUILD_INIT], links=[], root=tmp_path)
    assert len(failed) == 1
    assert "cannot read" in failed[0]
    assert "testpaths" in failed[0]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, encoding="utf-8")


def test_ignored_files_are_not_scanned(tmp_path: Path, monkeypatch) -> None:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    (tmp_path / ".gitignore").write_text("ontheloop/scratch/\nontheloop/__init__.py\nontheloop.py\n", encoding="utf-8")
    init = tmp_path / BUILD_INIT
    init.parent.mkdir(parents=True)
    init.write_text("", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "seed")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    names = {"scripts", "src", "tests"}

    def go() -> str:
        failed: list[str] = []
        validate_first_party_packages(failed, root_names=names)
        return "\n".join(failed)

    (tmp_path / "ontheloop" / "scratch").mkdir(parents=True)
    (tmp_path / "ontheloop" / "scratch" / "state.py").write_text("", encoding="utf-8")
    assert "state.py" not in go()
    assert "ontheloop/scratch" not in go()
    (tmp_path / "ontheloop" / "__init__.py").write_text("", encoding="utf-8")
    assert "ontheloop/__init__.py" in go()
    (tmp_path / "ontheloop" / "__init__.py").unlink()
    (tmp_path / "ontheloop.py").write_text("", encoding="utf-8")
    assert "ontheloop.py" in go()
    (tmp_path / "ontheloop.py").unlink()
    (tmp_path / "newpkg").mkdir()
    (tmp_path / "newpkg" / "__init__.py").write_text("", encoding="utf-8")
    assert "newpkg/__init__.py" in go()
    (tmp_path / "newpkg" / "__init__.py").unlink()
    (tmp_path / "newlink").symlink_to(tmp_path / "newpkg")
    assert "newlink" in go()


def test_git_failure_fails_without_raising(monkeypatch) -> None:
    monkeypatch.setattr(_common, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", ""))
    failed: list[str] = []
    validate_first_party_packages(failed, root_names=NAMES)
    assert len(failed) == 1


def test_live_tree_passes() -> None:
    result = subprocess.run(
        ["git", "ls-files", "-z"], capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT, check=True
    )
    paths = [p for p in result.stdout.split("\0") if p]
    failed: list[str] = []
    validate_first_party_packages(failed, paths=paths, links=[])
    declaration = registry.pop_declaration()
    assert failed == []
    assert declaration is not None
    assert declaration.kind == "examined"


def test_manifest_entry_runs_on_every_pr() -> None:
    entry = next(e for e in registry._entries_by_domain()["hygiene"] if e.name == "validate_first_party_packages")
    assert entry.module == "scripts.checks.hygiene.validate_first_party_packages"
    assert entry.pre is True
    assert entry.pre_globs is None
    assert entry.full_segment == "full_after_lint"


def _lists(tmp_path: Path, text: str, rel: str = "scripts/own.py") -> list[str]:
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text(text, encoding="utf-8")
    roots = tuple(SourceRoot(d) for d in ("scripts", "src", "packages/ontheloop-py/src/ontheloop"))
    return partial_root_lists(tmp_path, [rel], roots)


@pytest.mark.parametrize(
    "text",
    [
        'ROOTS = ("src", "scripts")\n',
        'ROOTS = ["src/", "tests/", "scripts/"]\n',
        'PATTERN = r"^(scripts|src|tests)/"\n',
        'x = "a".startswith(("scripts/", "src/"))\n',
    ],
)
def test_an_own_list_that_leaves_the_package_out_is_named(tmp_path: Path, text: str) -> None:
    assert _lists(tmp_path, text) == ["scripts/own.py:1"]


@pytest.mark.parametrize(
    "text",
    [
        'ROOTS = ("src", "scripts", "packages/ontheloop-py/src")\n',
        'ROOTS = ("src", "tests", "scripts", "packages/")\n',
        'PATTERN = r"^(scripts|src|packages|tests)/"\n',
        'ONE = ("scripts", "tests")\n',
        '"""scripts and src."""\n',
        "def broken(:\n",
    ],
)
def test_a_complete_list_or_no_list_passes(tmp_path: Path, text: str) -> None:
    assert _lists(tmp_path, text) == []


def test_exempt_files_and_tests_are_not_judged(tmp_path: Path) -> None:
    text = 'ROOTS = ("src", "scripts")\n'
    assert _lists(tmp_path, text, "tests/test_own.py") == []
    assert all(_lists(tmp_path, text, rel) == [] for rel in PARTIAL_LIST_EXEMPT)


def test_no_advisory_tool_keeps_its_own_root_list() -> None:
    tools = (
        "scripts/checks/decisions/consolidation_inventory/_citations.py",
        "scripts/checks/decisions/consolidation_inventory/_structured.py",
        "scripts/checks/hygiene/derived_list_scan.py",
        "scripts/ci_rca/coverage.py",
        "scripts/ci_rca/fingerprint.py",
        "scripts/recs_related/mentions.py",
        "scripts/recs_related/neighbourhood.py",
        "scripts/roadmap/plan_lint/companions.py",
        "scripts/roadmap/plan_scope_entry.py",
    )
    assert not set(tools) & set(PARTIAL_LIST_EXEMPT)
    assert partial_root_lists(_common.ROOT, tools, require_source_roots(_common.ROOT)) == []


def test_every_exempt_row_still_needs_its_exemption(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = list(PARTIAL_LIST_EXEMPT)
    monkeypatch.setattr(mod, "PARTIAL_LIST_EXEMPT", {})
    hits = partial_root_lists(_common.ROOT, rows, require_source_roots(_common.ROOT))
    assert {h.rsplit(":", 1)[0] for h in hits} == set(rows)


@pytest.mark.parametrize(
    ("linter", "init", "said"),
    [("scripts", True, "root packages differ: lib"), ("scripts\n    lib", False, "lib/__init__.py (missing)")],
)
def test_declared_roots_match_the_linter_and_are_regular_packages(tmp_path: Path, linter: str, init: bool, said: str) -> None:
    (tmp_path / ".importlinter").write_text(f"[importlinter]\nroot_packages =\n    {linter}\n", encoding="utf-8")
    declare_testpaths(tmp_path, "tests")
    declare_source_roots(tmp_path, "scripts", "lib")
    for name in ("scripts", *(["lib"] if init else [])):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("", encoding="utf-8")
    failed: list[str] = []
    validate_first_party_packages(failed, paths=[BUILD_INIT], links=[], root=tmp_path)
    assert len(failed) == 1 and said in failed[0]


def test_undeclared_source_roots_fail(tmp_path: Path) -> None:
    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_packages =\n    scripts\n", encoding="utf-8")
    declare_testpaths(tmp_path, "tests")
    failed: list[str] = []
    validate_first_party_packages(failed, paths=[BUILD_INIT], links=[], root=tmp_path)
    assert len(failed) == 1 and "is not declared" in failed[0]


def test_no_gating_check_keeps_its_own_root_list() -> None:
    assert "rec-6827" not in PARTIAL_LIST_EXEMPT.values()
