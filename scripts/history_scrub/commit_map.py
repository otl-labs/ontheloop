"""The one reader of the history-rewrite commit map, config/history_scrub/commit-map.txt (rec-5843).

The map is read at a base ref (git show origin/main:<path>, as _precommit_scope and _marker_guard read protected inputs),
never from the working tree, so a pull request cannot change its own map. No map at the ref is the identity; a ref the
clone cannot resolve is the identity too, with one stderr line the first time a full SHA the clone cannot resolve is
looked up. A malformed map, or a row whose old SHA is still reachable from the ref it was read at, is CommitMapError (a
map is valid only once its old commits are gone). Standard library only, so a system python3 can run it.

CLI:
  new-for SHA [--ref R] [--root D]                 print the translation of SHA (D defaults to the cwd)
  build --filter-repo-map P --repo R --out F       turn git-filter-repo's commit-map into the map file
"""

from __future__ import annotations

import argparse
import bisect
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Optional

MAP_PATH = "config/history_scrub/commit-map.txt"
BANNER = "# GENERATED -- DO NOT EDIT (python -m scripts.history_scrub.commit_map build)"
FORMAT_NOTE = "# One '<old> <new>' row per rewritten commit reachable from a branch or tag, sorted by old (rec-5843)."
DEFAULT_REF = "origin/main"
ZERO = "0" * 40
_FULL = re.compile(r"[0-9a-f]{40}")
_LOOKUP = re.compile(r"[0-9a-f]{7,40}")
_run = subprocess.run
_PARSED: dict[str, tuple[dict[str, str], dict[str, int]]] = {}
_REACHABLE: dict[tuple[str, str], frozenset[str]] = {}


class CommitMapError(ValueError):
    """The map at the ref cannot be used; each consumer maps this onto its own failure contract."""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(["git", *args], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")


def parse(text: str, label: str = MAP_PATH) -> tuple[dict[str, str], dict[str, int]]:
    """(old -> new, old -> line number); CommitMapError naming the line on any malformed row."""
    lines = text.splitlines()
    if not lines or lines[0] != BANNER:
        raise CommitMapError(f"{label} line 1: not the GENERATED banner")
    forward: dict[str, str] = {}
    numbers: dict[str, int] = {}
    seen_new: set[str] = set()
    for number, line in enumerate(lines[1:], start=2):
        if line.startswith("# "):
            continue
        parts = line.split(" ")
        if len(parts) != 2 or not all(_FULL.fullmatch(part) for part in parts):
            raise CommitMapError(f"{label} line {number}: not two lowercase 40-hex SHAs")
        old, new = parts
        if old == new:
            raise CommitMapError(f"{label} line {number}: an identity row")
        if old in forward or new in seen_new:
            raise CommitMapError(f"{label} line {number}: a duplicate old or new SHA")
        forward[old], numbers[old] = new, number
        seen_new.add(new)
    return forward, numbers


def render(rows: dict[str, str]) -> str:
    return "\n".join([BANNER, FORMAT_NOTE, *(f"{old} {rows[old]}" for old in sorted(rows))]) + "\n"


class CommitMap:
    """old -> new translation over the map at `ref` in `root`; loads on the first 7-40 hex lookup, once."""

    def __init__(self, root: Path | str, ref: str = DEFAULT_REF) -> None:
        self.root = Path(root)
        self.ref = ref
        self._forward: dict[str, str] = {}
        self._backward: dict[str, str] = {}
        self._olds: list[str] = []
        self._loaded = False
        self._available = True
        self._warned = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        listed = _git(self.root, "ls-tree", self.ref, "--", MAP_PATH)
        if listed.returncode != 0:
            self._available = False
            return
        if not listed.stdout.strip():
            return
        blob = listed.stdout.split()[2]
        parsed = _PARSED.get(blob)
        if parsed is None:
            shown = _git(self.root, "cat-file", "blob", blob)
            if shown.returncode != 0:
                raise CommitMapError(f"{MAP_PATH} at {self.ref}: blob {blob[:12]} unreadable")
            parsed = _PARSED.setdefault(blob, parse(shown.stdout, f"{MAP_PATH} at {self.ref}"))
        forward, numbers = parsed
        reachable = self._reachable()
        live = sorted((numbers[old], old) for old in forward if old in reachable)
        if live:
            number, old = live[0]
            raise CommitMapError(
                f"{MAP_PATH} at {self.ref} line {number}: old SHA {old[:12]} is reachable from {self.ref} "
                f"({len(live)} such rows); a map is valid only once its old commits are gone"
            )
        self._forward = forward
        self._backward = {new: old for old, new in forward.items()}
        self._olds = sorted(forward)

    def _reachable(self) -> frozenset[str]:
        head = _git(self.root, "rev-parse", "--verify", "--quiet", f"{self.ref}^{{commit}}")
        key = (str(self.root.resolve()), head.stdout.strip())
        if key not in _REACHABLE:
            listed = _git(self.root, "rev-list", key[1])
            if head.returncode != 0 or listed.returncode != 0:
                raise CommitMapError(f"{MAP_PATH} at {self.ref}: cannot list the commits reachable from {self.ref}")
            _REACHABLE[key] = frozenset(listed.stdout.split())
        return _REACHABLE[key]

    def _ready(self, sha: object) -> bool:
        """True when `sha` is a lookup the map can answer; warns once when the ref is unresolvable."""
        if not isinstance(sha, str) or not _LOOKUP.fullmatch(sha):
            return False
        self._load()
        if self._available:
            return True
        if not self._warned and len(sha) == 40 and _git(self.root, "cat-file", "-e", f"{sha}^{{commit}}").returncode:
            self._warned = True
            print(f"COMMIT_MAP UNAVAILABLE ref={self.ref} root={self.root}", file=sys.stderr)
        return False

    def new_for(self, sha: str) -> str:
        """The rewritten SHA for an old full SHA or a unique 7-39 hex prefix of one; anything else unchanged."""
        if not self._ready(sha):
            return sha
        if len(sha) == 40:
            return self._forward.get(sha, sha)
        start = bisect.bisect_left(self._olds, sha)
        matches = [old for old in self._olds[start : start + 2] if old.startswith(sha)]
        if len(matches) > 1:
            raise CommitMapError(f"{MAP_PATH} at {self.ref}: prefix {sha} matches more than one old SHA")
        return self._forward[matches[0]] if matches else sha

    def old_for(self, new: str) -> str:
        """The pre-rewrite SHA of a rewritten full SHA; anything else unchanged."""
        if not self._ready(new) or len(new) != 40:
            return new
        return self._backward.get(new, new)

    def aliases(self, new: str) -> tuple[str, ...]:
        """(new,) or (new, old): the SHAs run evidence for `new` may be recorded against."""
        old = self.old_for(new)
        return (new,) if old == new else (new, old)


def load(root: Path | str, ref: str = DEFAULT_REF) -> CommitMap:
    return CommitMap(root, ref)


def translator(root: Path | str, ref: str = DEFAULT_REF) -> Callable[[str], str]:
    """A lazily loading new_for to inject into a consumer that must not import this module."""
    return CommitMap(root, ref).new_for


def build(filter_repo_map: Path, repo: Path, out: Path) -> tuple[int, int, int]:
    """Write the map from git-filter-repo's commit-map: (rows, identity rows dropped, unreachable rows dropped)."""
    rows: dict[str, str] = {}
    identity = 0
    lines = filter_repo_map.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split() != ["old", "new"]:
        raise CommitMapError(f"{filter_repo_map} line 1: not git-filter-repo's 'old new' header")
    for number, line in enumerate(lines[1:], start=2):
        parts = line.split()
        if len(parts) != 2 or not all(_FULL.fullmatch(part) for part in parts):
            raise CommitMapError(f"{filter_repo_map} line {number}: not an '<old> <new>' row")
        old, new = parts
        if new == ZERO:
            raise CommitMapError(f"{filter_repo_map} line {number}: commit {old[:12]} was pruned by the rewrite")
        if old == new:
            identity += 1
            continue
        rows[old] = new
    listed = _git(repo, "rev-list", "--branches", "--tags")
    if listed.returncode != 0:
        raise CommitMapError(f"cannot list the commits reachable from {repo}'s branches and tags")
    reachable = set(listed.stdout.split())
    kept = {old: new for old, new in rows.items() if new in reachable}
    text = render(kept)
    parse(text, str(out))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return len(kept), identity, len(rows) - len(kept)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.history_scrub.commit_map")
    sub = parser.add_subparsers(dest="command", required=True)
    new_for = sub.add_parser("new-for", help="print the rewritten SHA for SHA (unchanged when unmapped)")
    new_for.add_argument("sha")
    new_for.add_argument("--ref", default=DEFAULT_REF)
    new_for.add_argument("--root", type=Path, default=Path("."))
    built = sub.add_parser("build", help="write the map from git-filter-repo's commit-map")
    built.add_argument("--filter-repo-map", type=Path, required=True)
    built.add_argument("--repo", type=Path, required=True)
    built.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "new-for":
            print(load(args.root, args.ref).new_for(args.sha))
            return 0
        rows, identity, unreachable = build(args.filter_repo_map, args.repo, args.out)
    except (CommitMapError, OSError) as exc:
        print(f"COMMIT_MAP ERROR {exc}", file=sys.stderr)
        return 2
    print(f"COMMIT_MAP BUILT rows={rows} identity_dropped={identity} unreachable_dropped={unreachable}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
