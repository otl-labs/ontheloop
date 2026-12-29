"""Pytest plugin: a test whose git call names an old commit of this repository fails (rec-5076).

Loaded from pyproject addopts, beside tests/fixtures/root_leak.py: an edit to tests/conftest.py would force the whole suite
into the fast tier. It watches subprocess.run, and fails at teardown too, because code under test may swallow the refusal.

Judged: each commit id of 7 to 40 hex digits in the arguments of a git call in this repository; both ends of A..B, and the
commit of <commit>:<path>. Left alone: HEAD, its parents, origin/main, the merge base, a commit the environment handed the run
when it started (its diff base; a test that sets the variable itself does not extend this), and an id that names no commit held
here. Out of reach, and passed: HEAD~N, --all and other revisions that name no id; an id under 7 digits, or one given on stdin
or in a file; a shell string; Popen, and a git call made by a program the test starts; a repository named by GIT_DIR or
GIT_WORK_TREE.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
# "-g" is how git describe spells a commit: v1-3-g<id>.
_COMMIT = re.compile(r"(?:(?<![0-9a-zA-Z])|(?<=-g))[0-9a-fA-F]{7,40}(?![0-9a-zA-Z])")
_LIVE = ("HEAD", "HEAD^1", "HEAD^2", "origin/main")
_HANDED = tuple(os.environ.values())

PINNED_COMMIT_REFUSAL = (
    "Test read commit {} of this repository. A test must not need old git history: save the input it takes from that "
    "commit as a file under tests/fixtures/historical_inputs (rec-5076)."
)


def _git(run: Any, *args: str) -> str:
    return run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()


def _directory(args: list[str], cwd: Any) -> Path:
    """Where the git call runs: its cwd, moved by the -C and --git-dir options before the subcommand."""
    where, rest = Path(os.fsdecode(cwd or os.getcwd())), iter(args)
    for arg in rest:
        if not arg.startswith("-"):
            break
        name, joined, value = arg.partition("=")
        if name in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and not joined:
            value = next(rest, "")
        if name in ("-C", "--git-dir"):
            where = where / value
    return where.resolve()


def pinned_commit(cmd: Any, cwd: Any, run: Any = subprocess.run) -> str | None:
    """The first old commit `cmd` names in this repository, or None. The commits a change is judged by are not old."""
    if not isinstance(cmd, (list, tuple)) or not cmd:
        return None
    program, *args = [os.fsdecode(a) if isinstance(a, (bytes, os.PathLike)) else str(a) for a in cmd]
    if Path(program).name != "git" or not _directory(args, cwd).is_relative_to(ROOT):
        return None
    named = [m.lower() for arg in args for m in _COMMIT.findall(arg.split(":", 1)[0])]
    if not named:
        return None
    live = [_git(run, "rev-parse", "--verify", "-q", ref) for ref in _LIVE]
    live += [_git(run, "merge-base", "origin/main", "HEAD"), *_HANDED]
    old = [sha for sha in named if not any(c.startswith(sha) for c in live)]
    return next((sha for sha in old if _git(run, "cat-file", "-t", sha) == "commit"), None)


@pytest.fixture(autouse=True)
def refused_commits(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Refuse the git calls pinned_commit finds; the marker reads_old_commit("rec-NNNN: why") opts a test out."""
    refused: list[str] = []
    marker = request.node.get_closest_marker("reads_old_commit")
    if marker is not None:
        if not (marker.args and re.match(r"rec-\d+: \S", str(marker.args[0]))):
            pytest.fail('reads_old_commit needs its reason: "rec-NNNN: why this test cannot save its input as a file"')
        yield refused
        return
    real_run = subprocess.run

    def _run(args: Any, *rest: Any, **kwargs: Any) -> Any:
        pinned = pinned_commit(args, kwargs.get("cwd"), real_run)
        if pinned is not None:
            refused.append(pinned)
            raise RuntimeError(PINNED_COMMIT_REFUSAL.format(pinned))
        return real_run(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "run", _run)
    yield refused
    if refused:
        pytest.fail(PINNED_COMMIT_REFUSAL.format(", ".join(refused)))
