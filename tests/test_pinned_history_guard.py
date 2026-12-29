"""The tests/fixtures/pinned_history.py refusal of git calls that name an old commit of this repository (rec-5076)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.fixtures.pinned_history import ROOT, pinned_commit

pytest_plugins = ["pytester"]
_PLUGINS = ("-p", "tests.fixtures.pinned_history", "-p", "no:randomly")


def _git(cwd: Path, *args: str) -> str:
    ident = ["-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *ident, *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stands in for this repository: old, merge base, origin/main, then HEAD~1 and HEAD on a branch from the merge base."""
    _git(tmp_path, "init", "-q")
    ids: list[str] = []
    for number in range(5):
        if number == 3:
            _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
            _git(tmp_path, "checkout", "-q", "-b", "work", ids[1])
        _git(tmp_path, "commit", "-q", "--allow-empty", "-m", str(number))
        ids.append(_git(tmp_path, "rev-parse", "HEAD"))
    monkeypatch.setattr("tests.fixtures.pinned_history.ROOT", tmp_path.resolve())
    return ids


def test_a_git_call_naming_an_old_commit_is_found(repo: list[str], tmp_path: Path) -> None:
    old = repo[0]
    for arg in (
        old,
        old[:8],
        f"{old}^",
        f"{old}:docs/x.md",
        f"{old}..HEAD",
        f"HEAD...{old}",
        f"{old}^{{commit}}",
        old.upper(),
        f"v1-3-g{old}",
    ):
        assert pinned_commit(["git", "show", arg], tmp_path) in (old, old[:8]), arg
    assert pinned_commit([b"git", b"show", old.encode()], tmp_path) == old
    outside = tmp_path.parent
    for options in (["-C", str(tmp_path)], ["-c", "a.b=c", "-C", str(tmp_path)], [f"--git-dir={tmp_path}/.git"]):
        assert pinned_commit(["git", *options, "show", old], outside) == old, options


def test_near_misses_are_left_alone(repo: list[str], tmp_path: Path) -> None:
    for sha in repo[1:]:
        assert pinned_commit(["git", "show", sha], tmp_path) is None
    assert pinned_commit(["git", "show", "f" * 40], tmp_path) is None
    assert pinned_commit(["git", "log", "-1", "HEAD"], tmp_path) is None
    assert pinned_commit(["git", "show", repo[0]], tmp_path.parent) is None
    assert pinned_commit(["git", "-C", str(tmp_path.parent), "show", repo[0]], tmp_path) is None
    assert pinned_commit(["echo", repo[0]], tmp_path) is None
    assert pinned_commit("git status", tmp_path) is None


def test_a_commit_handed_to_the_run_is_not_old(repo: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tests.fixtures.pinned_history._HANDED", (repo[0],))
    assert pinned_commit(["git", "cat-file", "-e", repo[0]], tmp_path) is None


def test_a_test_cannot_hand_itself_a_commit(repo: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_EVENT_BEFORE", "FULL_TIER_PREV"):
        monkeypatch.setenv(name, repo[0])
    assert pinned_commit(["git", "cat-file", "-e", repo[0]], tmp_path) == repo[0]


def test_forms_that_name_no_id_are_out_of_reach(repo: list[str], tmp_path: Path) -> None:
    for cmd in (
        ["git", "show", "HEAD~2"],
        ["git", "log", "--all"],
        ["git", "cat-file", "--batch"],
        ["git", "show", repo[0][:6]],
    ):
        assert pinned_commit(cmd, tmp_path) is None, cmd
    assert pinned_commit(f"git show {repo[0]}", tmp_path) is None


def test_the_plugin_refuses_it_in_a_test(refused_commits: list[str]) -> None:
    roots = subprocess.run(
        ["git", "rev-list", "--max-parents=0", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    oldest = roots.stdout.split()[0]
    with pytest.raises(RuntimeError, match="must not need old git history"):
        subprocess.run(["git", "cat-file", "-e", oldest], cwd=ROOT, check=False)
    assert refused_commits == [oldest]
    refused_commits.clear()


def test_the_marker_needs_a_rec_and_a_reason(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.reads_old_commit
        def test_bare(): ...

        @pytest.mark.reads_old_commit("because")
        def test_no_rec(): ...

        @pytest.mark.reads_old_commit("rec-1: why")
        def test_reasoned(): ...
        """
    )
    pytester.runpytest_inprocess(*_PLUGINS).assert_outcomes(passed=1, errors=2)


def test_a_swallowed_refusal_still_fails_the_test(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    pytester.makepyfile(
        f"""
        import subprocess

        def test_swallows():
            root = {str(ROOT)!r}
            cmd = ["git", "rev-list", "--max-parents=0", "HEAD"]
            oldest = subprocess.run(cmd, cwd=root, capture_output=True, text=True).stdout.split()[0]
            try:
                subprocess.run(["git", "show", oldest], cwd=root)
            except RuntimeError:
                pass
        """
    )
    pytester.runpytest_subprocess(*_PLUGINS).assert_outcomes(passed=1, errors=1)
