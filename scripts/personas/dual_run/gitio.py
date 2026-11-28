"""Read-only git access for the dual-run tool: git show, git log and rev-parse against origin/main, never the working tree."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

REF = "origin/main"
Git = Callable[..., str | None]


class GitError(RuntimeError):
    """A typed git failure; the message is one fixed class word."""


def make_git(root: Path) -> Git:
    def git(*args: str) -> str | None:
        done = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
        )
        return done.stdout if done.returncode == 0 else None

    return git


def show(git: Git, rev: str, path: str) -> str | None:
    return git("show", f"{rev}:{path}")


def commits(git: Git, paths: list[str], ref: str = REF) -> list[tuple[str, int]]:
    """(sha, committer epoch) of the commits on ref touching any path, oldest first."""
    out = git("log", "--reverse", "--format=%H %ct", ref, "--", *paths)
    if out is None:
        raise GitError("git_log_failed")
    rows = []
    for line in out.splitlines():
        sha, _, stamp = line.partition(" ")
        if sha and stamp.isdigit():
            rows.append((sha, int(stamp)))
    return rows


def tree_hash(git: Git, rev: str, path: str) -> str | None:
    out = git("rev-parse", f"{rev}:{path}")
    return out.strip() if out else None


def ensure_full_history(git: Git) -> None:
    if (git("rev-parse", "--is-shallow-repository") or "").strip() == "true":
        raise GitError("shallow_clone")
