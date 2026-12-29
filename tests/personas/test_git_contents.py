"""The listing, the content read by id, the copy match and the diff."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import git_contents, resolve_pr
from src.persona_backends.read_input import READ_CAP_BYTES

Contents = dict[str, bytes | tuple[str, bytes]]


def content_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - a git object id


def split(value: bytes | tuple[str, bytes]) -> tuple[str, bytes]:
    return value if isinstance(value, tuple) else ("100644", value)


def listing_doc(contents: Contents, truncated: bool = False) -> bytes:
    rows = []
    for path, value in contents.items():
        mode, data = split(value)
        kind = "commit" if mode == "160000" else "blob"
        rows.append({"path": path, "mode": mode, "type": kind, "sha": content_id(data)})
    return json.dumps({"tree": rows, "truncated": truncated}).encode()


def answer(url: str, trees: dict[str, Contents]) -> tuple[int, bytes] | None:
    """The response to a listing or content read over the named trees, or None for any other URL."""
    if "/git/trees/" in url:
        sha = url.split("/git/trees/")[1].split("?")[0]
        return 200, listing_doc(trees[sha])
    if "/git/blobs/" in url:
        wanted = url.rsplit("/", 1)[1]
        for contents in trees.values():
            for value in contents.values():
                if content_id(split(value)[1]) == wanted:
                    return 200, split(value)[1]
        return 404, b""
    return None


def write_copy(root: Path, contents: Contents) -> None:
    for path, value in contents.items():
        mode, data = split(value)
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(0o755 if mode == "100755" else 0o644)


def read_copy(root: Path) -> Contents:
    out: Contents = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        mode = "100755" if path.stat().st_mode & stat.S_IXUSR else "100644"
        out[path.relative_to(root).as_posix()] = (mode, path.read_bytes())
    return out


def _serve(monkeypatch: pytest.MonkeyPatch, head: Contents) -> list[str]:
    calls: list[str] = []

    def request(method: str, url: str, token: Any, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        calls.append(url)
        found = answer(url, {"head": head})
        assert found is not None, url
        return found

    monkeypatch.setattr(resolve_pr, "request", request)
    return calls


HEAD: Contents = {"a.txt": b"one\n", "d/run.sh": ("100755", b"echo\n"), "d/e/b.txt": b"two\n", "empty": b""}


def _tree(monkeypatch: pytest.MonkeyPatch, head: Contents) -> git_contents.Tree:
    _serve(monkeypatch, head)
    return git_contents.read_tree("o/r", "head", "t")


def test_a_copy_is_made_equal_to_the_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "copy"
    write_copy(root, HEAD)
    tree = _tree(monkeypatch, HEAD)
    calls = _serve(monkeypatch, HEAD)
    assert git_contents.match_tree(root, tree, "o/r", "t") == 0 and calls == []

    (root / "a.txt").write_bytes(b"other\n")
    (root / "d" / "e" / "b.txt").unlink()
    (root / "d" / "run.sh").chmod(0o644)
    (root / "extra" / "deep").mkdir(parents=True)
    (root / "extra" / "deep" / "x").write_text("x")
    (root / "empty").unlink()
    (root / "empty").mkdir()
    os.symlink(tmp_path, root / "link")
    assert git_contents.match_tree(root, tree, "o/r", "t") == 5
    assert read_copy(root) == {p: split(v) for p, v in HEAD.items()}
    assert not (root / "link").exists() and tmp_path.is_dir()


def test_a_file_in_place_of_a_folder_and_a_link_in_place_of_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "copy"
    outside = tmp_path / "outside"
    outside.write_text("kept")
    write_copy(root, {"d": b"a file", "other": b"x"})
    os.symlink(outside, root / "a.txt")
    tree = _tree(monkeypatch, HEAD)
    assert git_contents.match_tree(root, tree, "o/r", "t") == 6
    assert read_copy(root) == {p: split(v) for p, v in HEAD.items()}
    assert outside.read_text() == "kept"


@pytest.mark.parametrize(
    "tree",
    [
        {"link": ("120000", content_id(b"a"), "blob")},
        {"sub": ("160000", "c" * 40, "commit")},
        {"missing.txt": ("100644", "d" * 40, "blob")},
    ],
)
def test_a_copy_that_cannot_be_made_equal_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree: git_contents.Tree
) -> None:
    _serve(monkeypatch, HEAD)
    (tmp_path / "copy").mkdir()
    with pytest.raises(git_contents.Refused):
        git_contents.match_tree(tmp_path / "copy", tree, "o/r", "t")


def test_a_truncated_listing_a_budget_and_a_deadline_refuse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resolve_pr, "request", lambda *a, **k: (200, listing_doc(HEAD, truncated=True)))
    with pytest.raises(git_contents.Refused):
        git_contents.read_tree("o/r", "head", "t")
    tree = _tree(monkeypatch, HEAD)
    root = tmp_path / "copy"
    root.mkdir()
    with pytest.raises(git_contents.Refused):
        git_contents.match_tree(root, tree, "o/r", "t", max_fetch=1)
    with pytest.raises(git_contents.Refused):
        git_contents.match_tree(root, tree, "o/r", "t", seconds=0.0)
    with pytest.raises(git_contents.Refused):
        git_contents.match_tree(root, tree, "o/r", "t", cap=1)


@pytest.mark.parametrize("name", ["/abs", "../up", "a/../b", "", "./a", "a//b"])
def test_a_listing_path_outside_the_copy_is_refused(tmp_path: Path, name: str) -> None:
    root = tmp_path / "copy"
    write_copy(root, {"kept": b"x"})
    tree = {"new": ("100644", content_id(b"x"), "blob"), name: ("100644", content_id(b"x"), "blob")}
    with pytest.raises(git_contents.Refused):
        git_contents.match_tree(root, tree, "o/r", "t")
    assert read_copy(root) == {"kept": ("100644", b"x")}


def test_a_content_is_checked_by_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(resolve_pr, "request", lambda m, u, t, **k: calls.append(u) or (200, b"one\n"))
    later = time.monotonic() + 60
    good = content_id(b"one\n")
    assert git_contents.blob("o/r", good, "t", 10, later) == b"one\n"
    assert git_contents.blob("o/r", content_id(b"two\n"), "t", 10, later) is None
    assert git_contents.blob("o/r", good, "t", 3, later) is None
    assert len(calls) == 3
    assert git_contents.blob("o/r", "not-hex", "t", 10, later) is None
    assert git_contents.blob("o/r", good, "t", 10, time.monotonic() - 1) is None
    assert len(calls) == 3
    monkeypatch.setattr(resolve_pr, "request", lambda *a, **k: (500, b"one\n"))
    assert git_contents.blob("o/r", good, "t", 10, later) is None


def test_changed_paths_compare_mode_and_id() -> None:
    base = {"same": ("100644", "a", "blob"), "mode": ("100644", "b", "blob"), "gone": ("100644", "c", "blob")}
    head = {"same": ("100644", "a", "blob"), "mode": ("100755", "b", "blob"), "new": ("100644", "d", "blob")}
    assert git_contents.changed_paths(base, head) == {"mode", "gone", "new"}


def test_entry_problem_and_the_line_limit() -> None:
    limit = git_contents.LINE_LIMIT
    assert limit < READ_CAP_BYTES
    assert git_contents.entry_problem(b"") is None
    assert git_contents.entry_problem(b"a\n" + b"x" * limit + b"\nb\n") is None
    assert git_contents.entry_problem(b"a\n" + b"x" * (limit + 1)) == f"a line is over {limit} bytes"
    assert git_contents.entry_problem(b"\xff\xfe") == "not UTF-8 text"


def test_patch_shows_the_whole_change_and_the_modes() -> None:
    old = "".join(f"old {i}\n" for i in range(5000)).encode()
    new = "".join(f"new {i}\n" for i in range(5000)).encode()
    text = git_contents.patch(old, new, "100644", "100644", "a", "b")
    assert text.startswith("--- a/a\n+++ b/b\n@@")
    lines = text.split("\n")
    assert all(f"-old {i}" in lines and f"+new {i}" in lines for i in range(5000))
    assert git_contents.patch(b"x\n", b"x\n", "100644", "100755", "a", "a").split("\n")[:2] == [
        "old mode 100644",
        "new mode 100755",
    ]
    ends = git_contents.patch(b"x\n", b"x", "100644", "100644", "a", "a")
    assert "-x\n+x\n\\ No newline at end of file" in ends
    assert "+y" in git_contents.patch(None, b"y\n", None, "100644", "a", "a").split("\n")
    assert "-y" in git_contents.patch(b"y\n", None, "100644", None, "a", "a").split("\n")
    long_line = b"q" * (git_contents.LINE_LIMIT + 7) + b"\n"
    cut = git_contents.patch(long_line, b"q\n", "100644", "100644", "a", "a")
    assert f"[line of {git_contents.LINE_LIMIT + 7} bytes, cut]" in cut
    assert max(len(line) for line in cut.split("\n")) < READ_CAP_BYTES
    assert "-[old content of 2 bytes, not UTF-8 text]" in git_contents.patch(b"\xff\x00", b"t\n", None, None, "a", "a")
