"""The reader of a ref's first-parent commits, on a throwaway repository."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts.telemetry_verify.merged_commits import Commit, git_commits


def _git(root: Path, *args: str, day: int = 1) -> None:
    stamp = f"2026-11-0{day}T12:00:00+02:00"
    env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    identity = ["-c", "user.name=t", "-c", "user.email=a@b.c", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True, env=env)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "first", "-m", "body line")
    _git(tmp_path, "checkout", "-q", "-b", "side")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "on the side", day=2)
    _git(tmp_path, "checkout", "-q", "main")
    _git(tmp_path, "merge", "-q", "--no-ff", "-m", "merged", "side", day=3)
    return tmp_path


def test_first_parent_commits_come_newest_first_in_utc(repository: Path) -> None:
    merged, first = git_commits(repository, "main")
    assert (merged.subject, first.subject) == ("merged", "first")
    assert first == Commit(first.sha, datetime(2026, 11, 1, 10, tzinfo=timezone.utc), "first", "first\n\nbody line")
    assert len(first.sha) == 40 and first.committed_at.utcoffset() == timezone.utc.utcoffset(None)


def test_since_leaves_out_older_commits(repository: Path) -> None:
    found = git_commits(repository, "main", since=datetime(2026, 11, 2, tzinfo=timezone.utc))
    assert [commit.subject for commit in found] == ["merged"]


def test_a_ref_that_does_not_exist_raises(repository: Path) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        git_commits(repository, "nope")
