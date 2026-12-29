"""What git records for a commit: its listing, its contents by id, a copy made equal to it and a diff of two contents.

The head copy is matched to the head commit's listing, so every reader of it sees what the commit holds. Stdlib only.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import time
import urllib.parse
from pathlib import Path, PurePosixPath

from scripts.personas import resolve_pr

SHA = re.compile(r"[0-9a-f]{40}")
TYPES = ("blob", "tree", "commit")
REGULAR = ("100644", "100755")
LINE_LIMIT = 60_000
MAX_FETCH = 200
REPAIR_SECONDS = 120.0
CONTENT_CAP = 32 * 1024 * 1024
Tree = dict[str, tuple[str, str, str]]


class Refused(Exception):
    pass


def read_tree(repo: str, sha: str, token: str | None) -> Tree:
    status, raw = resolve_pr.request("GET", f"/repos/{repo}/git/trees/{sha}?recursive=1", token)
    doc = json.loads(raw) if status == 200 else None
    if not isinstance(doc, dict) or not isinstance(doc.get("tree"), list) or doc.get("truncated") is not False:
        raise Refused("tree read")
    out: Tree = {}
    for item in doc["tree"]:
        kind = item.get("type") if isinstance(item, dict) else None
        if kind not in TYPES:
            raise Refused("entry type")
        if kind == "tree":
            continue
        path, mode, blob_id = item.get("path"), item.get("mode"), item.get("sha")
        if not all(isinstance(v, str) and v for v in (path, mode, blob_id)):
            raise Refused("entry fields")
        out[path] = (mode, blob_id, kind)
    return out


def _content_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - a git object id, not a security digest


def blob(repo: str, sha: str, token: str | None, cap: int, deadline: float) -> bytes | None:
    """The content with this id, or None: a bad id, a passed deadline, a failed read, over the cap or another content."""
    if not SHA.fullmatch(sha) or time.monotonic() >= deadline:
        return None
    status, raw = resolve_pr.request(
        "GET", f"/repos/{repo}/git/blobs/{urllib.parse.quote(sha)}", token, accept="application/vnd.github.raw+json"
    )
    if status != 200 or len(raw) > cap or _content_id(raw) != sha:
        return None
    return raw


def changed_paths(base: Tree, head: Tree) -> set[str]:
    """The paths whose mode or id differ between two listings."""
    return {p for p in base.keys() | head.keys() if base.get(p, ("",))[:2] != head.get(p, ("",))[:2]}


def _check_listing(tree: Tree) -> None:
    for name, (mode, _, kind) in tree.items():
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or not path.parts or str(path) != name:
            raise Refused(f"listed path {name!r} is absolute, empty or leaves the tree")
        if kind != "blob" or mode not in REGULAR:
            raise Refused(f"listed entry {name!r} is not a regular file")


def _raise(exc: OSError) -> None:
    raise exc


def _walk(root: Path) -> tuple[list[str], list[str]]:
    """(files, folders) under root by relative path; a link of any kind counts as a file."""
    files: list[str] = []
    folders: list[str] = []
    for current, dirs, names in os.walk(root, followlinks=False, onerror=_raise):
        rel = Path(current).relative_to(root)
        for name in dirs:
            target = files if os.path.islink(os.path.join(current, name)) else folders
            target.append((rel / name).as_posix())
        files.extend((rel / name).as_posix() for name in names)
    return files, folders


def _matches(target: Path, mode: str, blob_id: str) -> tuple[bool, bool]:
    """(content matches, executable bit matches) for a listed path; a non-regular file matches neither."""
    try:
        info = os.lstat(target)
    except (FileNotFoundError, NotADirectoryError):
        return False, False
    if not stat.S_ISREG(info.st_mode):
        return False, False
    return _content_id(target.read_bytes()) == blob_id, bool(info.st_mode & stat.S_IXUSR) == (mode == "100755")


def match_tree(
    root: Path,
    tree: Tree,
    repo: str,
    token: str | None,
    *,
    max_fetch: int = MAX_FETCH,
    seconds: float = REPAIR_SECONDS,
    cap: int = CONTENT_CAP,
) -> int:
    """Make the copy at root hold exactly the listed files; return how many were fetched or removed. Raises Refused."""
    _check_listing(tree)
    deadline = time.monotonic() + seconds
    try:
        files, folders = _walk(root)
        removed = [rel for rel in files if rel not in tree]
        for rel in removed:
            os.unlink(root / rel)
        for rel in sorted(folders, key=len, reverse=True):
            if rel in tree:
                shutil.rmtree(root / rel)
        states = {rel: _matches(root / rel, mode, blob_id) for rel, (mode, blob_id, _) in tree.items()}
        wanted = [rel for rel, (content, _) in states.items() if not content]
        if len(wanted) > max_fetch:
            raise Refused(f"{len(wanted)} files differ from the listing, over the limit of {max_fetch}")
        for rel in wanted:
            data = blob(repo, tree[rel][1], token, cap, deadline)
            if data is None:
                raise Refused(f"the content of {rel!r} could not be fetched")
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.unlink(missing_ok=True)
            target.write_bytes(data)
        for rel, (content, mode_ok) in states.items():
            if not content or not mode_ok:
                os.chmod(root / rel, 0o755 if tree[rel][0] == "100755" else 0o644)
    except OSError as exc:
        raise Refused(f"the copy could not be matched: {exc}") from exc
    return len(removed) + len(wanted)


def entry_problem(data: bytes) -> str | None:
    """Why a content has no entry in a review input, or None."""
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "not UTF-8 text"
    if max(map(len, data.split(b"\n"))) > LINE_LIMIT:
        return f"a line is over {LINE_LIMIT} bytes"
    return None


def _old_lines(data: bytes) -> list[str]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return [f"[old content of {len(data)} bytes, not UTF-8 text]\n"]
    return _lines(text)


def _lines(text: str) -> list[str]:
    return [line for line in re.split(r"(?<=\n)", text) if line]


def _shown(line: str) -> str:
    body = line.removesuffix("\n")
    raw = body[1:].encode("utf-8")
    if len(raw) <= LINE_LIMIT:
        return body
    return f"{body[:1]}{raw[:LINE_LIMIT].decode('utf-8', errors='ignore')} [line of {len(raw)} bytes, cut]"


def patch(
    old: bytes | None, new: bytes | None, old_mode: str | None, new_mode: str | None, old_name: str, new_name: str
) -> str:
    """The unified diff of two contents, led by the mode lines when the modes differ; None is an absent side."""
    out = [f"old mode {old_mode}", f"new mode {new_mode}"] if old_mode and new_mode and old_mode != new_mode else []
    out += [f"--- a/{old_name}", f"+++ b/{new_name}"]
    before = _old_lines(old) if old is not None else []
    after = _lines(new.decode("utf-8")) if new is not None else []
    hunks = difflib.unified_diff(before, after, lineterm="", n=3)
    for index, line in enumerate(hunks):
        if index < 2:
            continue
        out.append(_shown(line))
        if line[:1] in ("-", "+", " ") and not line.endswith("\n"):
            out.append("\\ No newline at end of file")
    return "\n".join(out)
