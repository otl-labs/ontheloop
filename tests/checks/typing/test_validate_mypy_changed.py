"""Tests for scripts/checks/typing/validate_mypy_changed.py: which files a change makes it read, and what fails."""

from __future__ import annotations

import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from ontheloop.paths import use_project
from scripts.checks import registry
from scripts.checks.contracts import release_table
from scripts.checks.typing import _manifest, mypy_baseline
from scripts.checks.typing import validate_mypy_changed as check
from tests.fixtures.project_root import fixture_project, with_own_roles  # noqa: F401

_FILES = {
    "pyproject.toml": '[tool.mypy]\nfiles = ["scripts"]\n',
    "requirements-dev.txt": "mypy==2.5.0\nruff==0.16.7\n",
    "ontheloop/checks/mypy_baseline.yaml": "entries:\n  scripts/old.py: 1\n",
    "scripts/__init__.py": "",
    "scripts/core.py": "def size(name: str) -> int:\n    return len(name)\n",
    "scripts/user.py": "from scripts.core import size\n\nTOTAL: int = size('a')\n",
    "scripts/pack/__init__.py": "from scripts.pack._impl import run\n\n__all__ = ['run']\n",
    "scripts/pack/_impl.py": "def run() -> int:\n    return 1\n",
    "scripts/caller.py": "from scripts.pack import run\n\nN: int = run()\n",
    "scripts/far.py": "from scripts.user import TOTAL\n\nM: int = TOTAL\n",
    "scripts/old.py": "X: int = 'a'\n",
    "tests/test_core.py": "from scripts.core import size\n\nBAD: str = size('a')\n",
}


def _git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True)


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


@pytest.fixture
def project(fixture_project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:  # noqa: F811
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "FULL_TIER_LAST_GREEN"):
        monkeypatch.delenv(name, raising=False)
    with_own_roles(fixture_project)
    _write(fixture_project, _FILES)
    _git(fixture_project, "init", "-q", "-b", "work")
    _git(fixture_project, "add", "-A")
    _git(fixture_project, "commit", "-qm", "base")
    _git(fixture_project, "update-ref", "refs/remotes/origin/main", "HEAD")
    registry.pop_declaration()
    return fixture_project


class _Mypy:
    def __init__(self, stdout: str | None) -> None:
        self.stdout = stdout
        self.calls: list[list[str] | None] = []

    def __call__(self, failed: list[str], only: list[str] | None = None, tree: Path | None = None) -> str | None:
        if tree is not None:
            return "Success: no issues found in 1 source file\n"
        self.calls.append(only)
        return self.stdout


def _fake(monkeypatch: pytest.MonkeyPatch, stdout: str | None = "Success: no issues found in 1 source file\n") -> _Mypy:
    fake = _Mypy(stdout)
    monkeypatch.setattr(mypy_baseline, "mypy_stdout", fake)
    return fake


def _run() -> list[str]:
    failed: list[str] = []
    check.validate_mypy_changed(failed)
    return failed


def test_the_check_runs_on_every_pull_request() -> None:
    entry = next(e for e in _manifest.ENTRIES if e.name == "validate_mypy_changed")
    assert entry.pre and entry.pre_globs is None and entry.full_segment is None


def test_the_check_does_not_ship() -> None:
    row = release_table.load().resolve("scripts/checks/typing/validate_mypy_changed.py")
    assert row is not None and (row.kind, row.bucket) == ("bucket", release_table.REASONED)


def test_a_change_that_breaks_an_unchanged_user_fails_and_prints_the_line(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(project, {"scripts/core.py": "def size(name: str) -> str:\n    return name\n"})
    assert _run() == ["mypy errors in changed files"]
    out = capsys.readouterr().out
    assert "scripts/user.py: 1 type error(s), 0 allowed:" in out
    assert "scripts/user.py:3: error: Incompatible types in assignment" in out
    assert "tests/test_core.py" not in out


_BROKEN = "def size(name: str) -> str:\n    return name\n"


def _break_main(project: Path) -> None:
    _write(project, {"scripts/core.py": _BROKEN})
    _git(project, "commit", "-qam", "main breaks scripts/user.py")
    _git(project, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_an_error_main_already_holds_never_stops_a_change(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _break_main(project)
    _write(project, {"scripts/core.py": _BROKEN + "\n# edited\n"})
    assert _run() == []
    assert "scripts/user.py: 1 type error(s), all of them already on the base" in capsys.readouterr().out


def test_one_more_error_beside_an_inherited_one_fails(project: Path) -> None:
    _break_main(project)
    _write(project, {"scripts/user.py": _FILES["scripts/user.py"] + "MORE: int = 'b'\n"})
    assert _run() == ["mypy errors in changed files"]


def test_an_unreadable_base_excuses_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _break_main(project)
    real = check._common.run
    monkeypatch.setattr(
        check._common, "run", lambda cmd, **kw: real(["false"] if cmd[:2] == ["git", "archive"] else cmd, **kw)
    )
    _write(project, {"scripts/core.py": _BROKEN + "\n# edited\n"})
    assert _run() == ["mypy errors in changed files"]


@pytest.mark.parametrize(
    ("edited", "read"),
    [
        ("scripts/core.py", ["scripts/core.py", "scripts/user.py"]),
        ("scripts/pack/_impl.py", ["scripts/caller.py", "scripts/pack/__init__.py", "scripts/pack/_impl.py"]),
        ("scripts/far.py", ["scripts/far.py"]),
    ],
)
def test_reads_the_changed_files_and_the_files_that_use_them(
    project: Path, monkeypatch: pytest.MonkeyPatch, edited: str, read: list[str]
) -> None:
    fake = _fake(monkeypatch)
    (project / edited).write_text(_FILES[edited] + "\n# edited\n", encoding="utf-8")
    assert _run() == []
    assert fake.calls == [read]


def test_an_untracked_source_file_is_read(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    _write(project, {"scripts/new.py": "A = 1\n"})
    assert _run() == []
    assert fake.calls == [["scripts/new.py"]]


@pytest.mark.parametrize("edited", ["tests/test_core.py", "requirements-dev.txt", "pyproject.toml"])
def test_no_source_file_means_no_run(project: Path, monkeypatch: pytest.MonkeyPatch, edited: str) -> None:
    fake = _fake(monkeypatch)
    (project / edited).write_text(_FILES[edited] + "\n# edited\n", encoding="utf-8")
    assert _run() == []
    assert fake.calls == []
    declaration = registry.pop_declaration()
    assert declaration is not None and (declaration.kind, declaration.count) == ("examined", 0)


@pytest.mark.parametrize(
    ("edited", "text"),
    [
        ("requirements-dev.txt", "mypy==2.6.0\nruff==0.16.7\n"),
        ("requirements-dev.txt", "mypy==2.5.0\nruff==0.16.7\ntypes-pyyaml==6.0.12\n"),
        ("pyproject.toml", '[tool.mypy]\nfiles = ["scripts"]\nstrict_equality = true\n'),
    ],
)
def test_a_changed_mypy_pin_or_setting_reads_the_whole_tree(
    project: Path, monkeypatch: pytest.MonkeyPatch, edited: str, text: str
) -> None:
    fake = _fake(monkeypatch, "scripts/far.py:1: error: new rule  [misc]\nFound 1 error in 1 file\n")
    _write(project, {edited: text})
    assert _run() == ["mypy errors in changed files"]
    assert fake.calls == [None]


def test_no_base_reads_the_whole_tree(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    _git(project, "update-ref", "-d", "refs/remotes/origin/main")
    assert _run() == []
    assert fake.calls == [None]


@pytest.mark.parametrize(("count", "verdict"), [(1, []), (2, ["mypy errors in changed files"])])
def test_the_baseline_count_is_allowed_and_one_more_is_not(
    project: Path, monkeypatch: pytest.MonkeyPatch, count: int, verdict: list[str]
) -> None:
    _fake(monkeypatch, "scripts/old.py:1: error: bad  [assignment]\n" * count + "Found errors in 1 file\n")
    _write(project, {"scripts/old.py": "X: int = 'b'\n"})
    assert _run() == verdict


@pytest.mark.parametrize(("module", "verdict"), [("duckdb.x", []), ("scripts.gone", ["mypy errors in changed files"])])
def test_only_a_missing_module_of_our_own_counts(
    project: Path, monkeypatch: pytest.MonkeyPatch, module: str, verdict: list[str]
) -> None:
    line = f'scripts/core.py:1: error: Cannot find implementation or library stub for module named "{module}"'
    _fake(monkeypatch, f"{line}  [import-not-found]\nFound 1 error in 1 file\n")
    _write(project, {"scripts/core.py": "import x\n"})
    assert _run() == verdict


def test_a_run_that_stops_early_outside_the_source_folders_fails(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, "lib/a.pyi:1: error: bad  [syntax]\nFound 1 error in 1 file (errors prevented further checking)\n")
    _write(project, {"scripts/core.py": "A = 1\n"})
    assert _run() == ["mypy errors in changed files: mypy stopped before it had read every file"]


def test_a_run_with_no_verdict_adds_no_pass(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake(monkeypatch, None)
    _write(project, {"scripts/core.py": "A = 1\n"})
    _run()
    assert "No new type errors." not in capsys.readouterr().out


def test_undeclared_source_folders_fail_by_name(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    _write(project, {"pyproject.toml": "[project]\nname = 'x'\n"})
    failed = _run()
    assert len(failed) == 1 and "[tool.mypy] files is not declared" in failed[0]
    assert fake.calls == []


def test_an_unreadable_git_diff_is_not_read_as_no_change(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    real = check._common.run
    monkeypatch.setattr(check._common, "run", lambda cmd, **kw: real(["false"] if cmd[:2] == ["git", "diff"] else cmd, **kw))
    _write(project, {"scripts/core.py": _BROKEN})
    assert _run() == ["mypy errors in changed files: git diff failed, so the change cannot be read"]
    assert fake.calls == []


@pytest.mark.parametrize("stdout", [None, "Success: no issues found in 1 source file\n"])
def test_every_exit_declares_what_it_examined(project: Path, monkeypatch: pytest.MonkeyPatch, stdout: str | None) -> None:
    _fake(monkeypatch, stdout)
    _write(project, {"scripts/far.py": "A = 1\n"})
    _run()
    declaration = registry.pop_declaration()
    assert declaration is not None and (declaration.kind, declaration.count) == ("examined", 0 if stdout is None else 1)


def test_undeclared_source_folders_still_declare(project: Path) -> None:
    _write(project, {"pyproject.toml": "[project]\nname = 'x'\n"})
    _run()
    assert registry.pop_declaration() is not None


@pytest.mark.parametrize(
    "where", ["scripts/core.py:1:5: error", "scripts/core.py:1:5:1:9: error", "{root}/scripts/core.py:1: error"]
)
def test_every_position_and_path_setting_of_mypy_is_read(project: Path, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    _fake(monkeypatch, f"{where.format(root=project)}: bad  [assignment]\nFound 1 error in 1 file\n")
    _write(project, {"scripts/core.py": "A = 1\n"})
    assert _run() == ["mypy errors in changed files"]


@pytest.mark.parametrize("staged", [False, True])
def test_a_file_name_that_git_quotes_is_still_read(project: Path, monkeypatch: pytest.MonkeyPatch, staged: bool) -> None:
    fake = _fake(monkeypatch)
    _write(project, {"scripts/caf\u00e9.py": "A = 1\n"})
    if staged:
        _git(project, "add", "-A")
    assert _run() == []
    assert fake.calls == [["scripts/caf\u00e9.py"]]


@pytest.mark.parametrize(("edited", "text"), [("pyproject.toml", "[tool.mypy\n"), ("requirements-dev.txt", "mypy==2.6.0\n")])
def test_settings_that_cannot_be_compared_count_as_changed(project: Path, edited: str, text: str) -> None:
    (project / edited).write_text(text, encoding="utf-8")
    assert check._checker_changed({edited}, "HEAD")


def test_a_base_without_the_settings_file_counts_as_changed(project: Path) -> None:
    assert check._checker_changed({"requirements-dev.txt"}, "no-such-commit")


_LATE = {"scripts/core.py": "def size(name: str) -> int:\n    return 0\n"}


def test_the_check_collects_the_run_that_was_started_early(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    answer = threading.Event()
    calls: list[list[str] | None] = []

    def slow_mypy(failed: list[str], only: list[str] | None = None, tree: Path | None = None) -> str:
        calls.append(only)
        started.set()
        assert answer.wait(30)
        failed.append("a note from the early run")
        return "Success: no issues found in 1 source file\n"

    monkeypatch.setattr(mypy_baseline, "mypy_stdout", slow_mypy)
    _write(project, _LATE)
    check.start_early()
    assert started.wait(30)
    answer.set()
    assert _run() == ["a note from the early run"]
    assert calls == [["scripts/core.py", "scripts/user.py"]]


def test_the_early_run_reads_the_callers_project_root(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read_in: list[Path] = []

    def mypy_here(failed: list[str], only: list[str] | None = None, tree: Path | None = None) -> str:
        read_in.append(tree or check._common.ROOT)
        return "Success: no issues found in 1 source file\n"

    monkeypatch.setattr(mypy_baseline, "mypy_stdout", mypy_here)
    _write(project, _LATE)
    check.start_early()
    assert _run() == []
    assert read_in == [project]
    # A run read in another project is not collected, even when it read files of the same names.
    other = project.parent / f"{project.name}-other"
    shutil.copytree(project, other)
    check.start_early()
    with use_project(other):
        assert _run() == []
    assert sorted(read_in[1:]) == sorted([project, other])


def test_an_early_run_that_read_other_files_is_not_used(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    _write(project, _LATE)
    check.start_early()
    _write(project, {"scripts/old.py": "X: int = 2\n"})
    assert _run() == []
    assert check._early is None
    assert fake.calls == [["scripts/core.py", "scripts/user.py"], ["scripts/core.py", "scripts/old.py", "scripts/user.py"]]


def test_an_early_run_serves_one_check_only(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    _write(project, _LATE)
    check.start_early()
    assert _run() == _run() == []
    assert len(fake.calls) == 2


@pytest.mark.parametrize("why", ["no source change", "undeclared", "git diff fails", "import graph raises"])
def test_nothing_starts_early_when_there_is_nothing_to_read(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], why: str
) -> None:
    fake = _fake(monkeypatch)
    _write(project, _LATE)
    check.start_early()
    if why == "no source change":
        _write(project, {"scripts/core.py": _FILES["scripts/core.py"]})
    elif why == "undeclared":
        _write(project, {"pyproject.toml": "[project]\nname = 'x'\n"})
    elif why == "git diff fails":
        real = check._common.run
        monkeypatch.setattr(
            check._common, "run", lambda cmd, **kw: real(["false"] if cmd[:2] == ["git", "diff"] else cmd, **kw)
        )
    else:

        def broken(*_args: object) -> list[str]:
            raise ValueError("no graph")

        monkeypatch.setattr(check, "_with_importers", broken)
    capsys.readouterr()
    check.start_early()
    assert check._early is None and len(fake.calls) <= 1
    assert capsys.readouterr().out == ""


def test_a_crash_in_the_early_run_is_the_checks_crash(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*_args: object) -> str:
        raise OSError("no room")

    monkeypatch.setattr(mypy_baseline, "mypy_stdout", crash)
    _write(project, _LATE)
    check.start_early()
    with pytest.raises(OSError, match="^no room$"):
        _run()
