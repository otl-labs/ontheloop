"""The run's sidecar read skips a lookup only for a sidecar it can show is untouched (rec-7734)."""

from __future__ import annotations

import subprocess

import pytest

from scripts.checks import _common
from scripts.checks.roadmap import _plan_sidecar_reads as reads
from scripts.roadmap import approved_text


def _git(root, *args: str) -> str:
    identity = ["-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / approved_text.SIDECAR_DIR).mkdir(parents=True)
    for slug in ("kept", "edited"):
        (tmp_path / approved_text.sidecar_rel(slug)).write_text("x: 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    (tmp_path / approved_text.sidecar_rel("edited")).write_text("x: 2\n", encoding="utf-8")
    (tmp_path / approved_text.sidecar_rel("fresh")).write_text("x: 3\n", encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    reads.hold()
    yield tmp_path
    reads.release()


def _spoil(monkeypatch, command: str, **changes) -> None:
    real_run = _common.run

    def spoiled(cmd, **kwargs):
        result = real_run(cmd, **kwargs)
        if cmd[1] == command:
            for name, value in changes.items():
                setattr(result, name, value)
        return result

    monkeypatch.setattr(_common, "run", spoiled)


def test_only_an_unlisted_sidecar_with_a_base_copy_is_untouched(repo):
    assert reads.untouched("kept", "HEAD")
    assert not reads.untouched("edited", "HEAD")
    assert not reads.untouched("fresh", "HEAD")
    _git(repo, "add", "-A")  # staged: in the diff, no base copy
    reads.hold()
    assert not reads.untouched("fresh", "HEAD")


def test_a_missing_base_object_is_not_untouched(repo):
    sha = _git(repo, "rev-parse", f"HEAD:{approved_text.sidecar_rel('kept')}")
    (repo / ".git/objects" / sha[:2] / sha[2:]).unlink()
    assert not reads.untouched("kept", "HEAD")


def test_a_symlinked_sidecar_is_never_untouched(repo):
    link = repo / approved_text.sidecar_rel("kept")
    link.unlink()
    link.symlink_to("edited.yaml")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "link")
    assert not reads.untouched("kept", "HEAD")


@pytest.mark.parametrize(
    ("command", "changes"),
    [
        ("diff", {"returncode": 1}),
        ("ls-files", {"returncode": 1}),
        ("cat-file", {"returncode": 1}),
        ("diff", {"stdout": b"M\0"}),
        ("cat-file", {"stdout": b""}),
    ],
)
def test_an_unusable_read_leaves_every_sidecar_its_lookup(repo, monkeypatch, command, changes):
    _spoil(monkeypatch, command, **changes)
    assert not reads.untouched("kept", "HEAD")


def test_no_held_read_or_no_base_leaves_the_lookup(repo):
    assert not reads.untouched("kept", None)
    reads.release()
    assert not reads.untouched("kept", "HEAD")


def test_the_root_is_read_at_each_call(repo, monkeypatch, tmp_path_factory):
    monkeypatch.setattr(_common, "ROOT", tmp_path_factory.mktemp("not-a-repository"))
    assert not reads.untouched("kept", "HEAD")
