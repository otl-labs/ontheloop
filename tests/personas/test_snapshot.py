"""The head-tree snapshot: links and out-of-tree members are refused; the read helper refuses a planted symlink."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
from pathlib import Path

import pytest

from scripts.personas import materialise, resolve_pr, snapshot


def _tar(members: list[tuple[str, str, bytes | str]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, kind, payload in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                data = payload if isinstance(payload, bytes) else payload.encode()
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = str(payload)
                tar.addfile(info)
            elif kind == "hardlink":
                info.type = tarfile.LNKTYPE
                info.linkname = str(payload)
                tar.addfile(info)
    return buf.getvalue()


def test_clean_tarball_extracts_regular_files_only(tmp_path: Path) -> None:
    data = _tar([("repo-sha/a.txt", "file", "hello"), ("repo-sha/d/b.txt", "file", "x")])
    assert snapshot.extract(data, tmp_path / "snap") == 2
    assert (tmp_path / "snap" / "a.txt").read_text() == "hello"
    assert (tmp_path / "snap" / "d" / "b.txt").read_text() == "x"


@pytest.mark.parametrize(
    "members",
    [
        [("r/a", "file", "x"), ("r/link", "symlink", "a")],
        [("r/a", "file", "x"), ("r/hard", "hardlink", "r/a")],
        [("/abs", "file", "x")],
        [("r/../escape", "file", "x")],
    ],
)
def test_unsafe_member_is_refused(tmp_path: Path, members: list[tuple[str, str, bytes | str]]) -> None:
    with pytest.raises(snapshot.SnapshotRefused):
        snapshot.extract(_tar(members), tmp_path / "snap")


def test_unreadable_tarball_is_refused(tmp_path: Path) -> None:
    with pytest.raises(snapshot.SnapshotRefused):
        snapshot.extract(b"not a tarball", tmp_path / "snap")


def test_refusal_makes_every_route_input_unusable(tmp_path: Path) -> None:
    out = tmp_path / "prepared"
    out.mkdir()
    resolution = {"change_id": "o/r#1", "head_sha": "a" * 40}
    materialise.materialise(tmp_path / "snap", out, resolution, ["route_a", "route_b"], [], usable=False)
    for route in ("route_a", "route_b"):
        assert json.loads((out / f"failure-{route}.json").read_text())["failure"] == "input_unusable"
        assert not (out / f"input-{route}.json").exists()


def test_read_helper_refuses_a_symlink_planted_after_extraction(tmp_path: Path) -> None:
    root = tmp_path / "snap"
    root.mkdir()
    (root / "real.txt").write_text("secret")
    os.symlink(root / "real.txt", root / "link.txt")
    (root / "d").mkdir()
    os.symlink(root, root / "d" / "loop")
    assert snapshot.read_bytes(root, "real.txt") == b"secret"
    assert snapshot.read_bytes(root, "missing.txt") is None
    with pytest.raises(snapshot.SnapshotRefused):
        snapshot.read_bytes(root, "link.txt")
    with pytest.raises(snapshot.SnapshotRefused):
        snapshot.read_bytes(root, "d/loop/real.txt")
    with pytest.raises(snapshot.SnapshotRefused):
        snapshot.read_bytes(root, "d")
    with pytest.raises(snapshot.SnapshotRefused):
        snapshot.read_bytes(root, "../outside")


def test_fetch_verb_records_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prepared").mkdir()
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps({"head_sha": "a" * 40}))
    monkeypatch.setenv("PERSONA_SNAPSHOT", str(tmp_path / "snap"))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    bad = _tar([("r/link", "symlink", "x")])
    monkeypatch.setattr(resolve_pr, "request", lambda *a, **k: (200, bad))
    assert snapshot.main([]) == 0
    assert json.loads((tmp_path / "prepared" / "snapshot.json").read_text())["ok"] is False


def test_fetch_refuses_to_run_without_the_snapshot_variable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PERSONA_SNAPSHOT", raising=False)
    with pytest.raises(RuntimeError):
        snapshot.main([])


def _id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - a git object id


def _fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, archive: dict[str, bytes], listed: dict[str, tuple[str, bytes]]
) -> dict[str, object]:
    """Run the verb against an archive and a head listing that may differ."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prepared").mkdir()
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps({"head_sha": "a" * 40}))
    monkeypatch.setenv("PERSONA_SNAPSHOT", str(tmp_path / "snap"))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    data = _tar([(f"r/{path}", "file", value) for path, value in archive.items()])
    rows = [
        {"path": path, "mode": mode, "type": "commit" if mode == "160000" else "blob", "sha": _id(value)}
        for path, (mode, value) in listed.items()
    ]
    contents = {_id(value): value for _, value in listed.values()}

    def request(method: str, url: str, token: str | None, *a: object, **k: object) -> tuple[int, bytes]:
        if "/git/trees/" in url:
            return 200, json.dumps({"tree": rows, "truncated": False}).encode()
        return 200, contents[url.rsplit("/", 1)[1]] if "/git/blobs/" in url else data

    monkeypatch.setattr(resolve_pr, "request", request)
    assert snapshot.main([]) == 0
    return json.loads((tmp_path / "prepared" / "snapshot.json").read_text())


def test_the_copy_matches_the_commit_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    listed = {"a.txt": ("100644", b"listed\n"), "d/b.txt": ("100644", b"b\n"), "run.sh": ("100755", b"echo\n")}
    archive = {"a.txt": b"other\n", "extra.txt": b"x\n", "run.sh": b"echo\n"}
    assert _fetch(tmp_path, monkeypatch, archive, listed)["ok"] is True
    root = tmp_path / "snap"
    held = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}
    assert {n: ("100755" if os.access(p, os.X_OK) else "100644", p.read_bytes()) for n, p in held.items()} == listed


def test_a_copy_that_cannot_match_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    listed = {"a.txt": ("100644", b"a\n"), "sub": ("160000", b"s")}
    state = _fetch(tmp_path, monkeypatch, {"a.txt": b"a\n"}, listed)
    assert state["ok"] is False and "does not match the commit listing" in str(state["reason"])
