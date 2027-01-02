"""The zero lock of validate_file_location_roots (rec-5941): a directory at zero stays at zero.

A directory is the parent directory of a core-tree .py file (non-recursive). A directory whose modules hold zero
module-location roots (or zero gated repository paths) at the diff base must hold zero of that kind at head, and so must
a new subdirectory under it (it takes the base totals of its nearest ancestor holding a core-tree .py at the base, within
the same tree). Derived from the diff base, no roster (Decision 187 cl.1). Each counter is locked on its own. This module
imports neither counter: the host injects roots_of and gated_of, with the trees and exempt paths, so no import cycle forms.
"""

from __future__ import annotations

import subprocess
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from scripts.checks import _common

RootsOf = Callable[[str], Sequence[int]]
GatedOf = Callable[[str, str, str], list[tuple[int, str]] | None]
_PARSE_ERRORS = (SyntaxError, ValueError, RecursionError)
_FIX = "name the content through a path role, ontheloop.paths.contract, or for package data importlib.resources"


@dataclass
class _Counts:
    roots: list[tuple[str, int]]
    gated: list[tuple[str, int, str]]


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return _common.run(["git", *args], cwd=str(root), capture_output=True)


def _lines(data: bytes) -> list[str]:
    return [p for p in data.decode("utf-8", errors="replace").split("\0") if p]


def _dir(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _by_directory(paths: Iterable[str], trees: Sequence[str]) -> dict[str, set[str]]:
    found: defaultdict[str, set[str]] = defaultdict(set)
    for rel in paths:
        if _in_tree(rel, trees):
            found[_dir(rel)].add(rel)
    return dict(found)


def _in_tree(rel: str, trees: Sequence[str]) -> bool:
    return rel.endswith(".py") and any(rel.startswith(t + "/") for t in trees)


def _tree_of(directory: str, trees: Sequence[str]) -> str | None:
    return next((t for t in trees if directory == t or directory.startswith(t + "/")), None)


def _listing(root: Path, failed: list[str], what: str, *args: str) -> list[str] | None:
    result = _git(root, *args)
    if result.returncode != 0:
        failed.append(f"zero lock: {what} failed: {result.stderr.decode('utf-8', errors='replace').strip()}")
        return None
    return _lines(result.stdout)


class _Lock:
    def __init__(
        self,
        tree: Path,
        base: str,
        failed: list[str],
        roots_of: RootsOf,
        gated_of: GatedOf,
        trees: Sequence[str],
        exempt: Collection[str],
    ) -> None:
        self.tree, self.base, self.failed = tree, base, failed
        self.roots_of, self.gated_of, self.trees, self.exempt = roots_of, gated_of, trees, exempt
        self.base_dirs: dict[str, set[str]] = {}
        self.head_dirs: dict[str, set[str]] = {}
        self.touched: set[str] = set()

    def load(self) -> bool:
        globs = [f"{t}/*.py" for t in self.trees]
        t, f, b = self.tree, self.failed, self.base
        base_all = _listing(t, f, f"git ls-tree {b}", "ls-tree", "-r", "--name-only", "-z", b)
        changed = _listing(t, f, f"git diff against {b}", "diff", "-z", "--name-only", "--no-renames", b, "--", *globs)
        tracked = _listing(t, f, "tracked listing", "ls-files", "-z", "--", *globs)
        others = _listing(t, f, "untracked listing", "ls-files", "-z", "--others", "--exclude-standard", "--", *globs)
        if base_all is None or changed is None or tracked is None or others is None:
            return False
        self.base_dirs = _by_directory(base_all, self.trees)
        self.head_dirs = _by_directory((p for p in (*tracked, *others) if (t / p).is_file()), self.trees)
        self.touched = set(changed) | set(others)
        return True

    def read(self, rel: str, side: str) -> str | None:
        """The text of one side; None, with a finding, when it cannot be read. A base file the tree lacks is read from git."""
        if side == "base" and (rel in self.touched or not (self.tree / rel).is_file()):
            shown = _git(self.tree, "show", f"{self.base}:{rel}")
            if shown.returncode != 0:
                err = shown.stderr.decode("utf-8", errors="replace").strip()
                self.failed.append(f"zero lock: git show {self.base}:{rel} failed: {err}")
                return None
            return shown.stdout.decode("utf-8", errors="replace")
        try:
            return (self.tree / rel).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self.failed.append(f"zero lock: cannot read {rel}: {exc}")
            return None

    def count(self, rel: str, side: str) -> tuple[list[int], list[tuple[int, str]]] | None:
        text = self.read(rel, side)
        if text is None:
            return None
        try:
            roots = [] if rel in self.exempt else list(self.roots_of(text))
        except _PARSE_ERRORS:
            return None
        gated = self.gated_of(rel, text, side)
        return None if gated is None else (roots, gated)

    def base_directory(self, directory: str) -> str | None:
        if directory in self.base_dirs:
            return directory
        top = _tree_of(directory, self.trees)
        parents = [a for a in _ancestors(directory) if _tree_of(a, self.trees) == top]
        return next((a for a in parents if a in self.base_dirs), None)

    def totals(self, base_dir: str, directory: str) -> tuple[_Counts, _Counts]:
        base_set, head_set = self.base_dirs[base_dir], self.head_dirs.get(directory, set())
        base_total, head_total = _Counts([], []), _Counts([], [])
        for rel in sorted(base_set | head_set):
            sides = {}
            if base_total.roots and base_total.gated:
                for side, held in (("base", base_set), ("head", head_set)):
                    if rel in held:
                        self.read(rel, side)
                continue
            if rel in base_set:
                sides["base"] = self.count(rel, "base")
            if rel in head_set:
                sides["head"] = self.count(rel, "head")
            if any(v is None for v in sides.values()):
                continue
            for side, total in (("base", base_total), ("head", head_total)):
                found = sides.get(side)
                if found is not None:
                    total.roots += [(rel, n) for n in found[0]]
                    total.gated += [(rel, n, lit) for n, lit in found[1]]
        return base_total, head_total

    def check(self, directory: str) -> None:
        base_dir = self.base_directory(directory)
        if base_dir is None:
            return
        base_total, head_total = self.totals(base_dir, directory)
        if not base_total.roots and head_total.roots:
            sites = ", ".join(f"{p}:{n}" for p, n in head_total.roots)
            self.failed.append(
                f"zero lock: {directory} held no module-location roots at the base and holds {len(head_total.roots)} "
                f"at head ({sites}); {_FIX}"
            )
        if not base_total.gated and head_total.gated:
            sites = ", ".join(f"{p}:{n} {lit}" for p, n, lit in head_total.gated)
            self.failed.append(
                f"zero lock: {directory} held no gated repository paths at the base and holds {len(head_total.gated)} "
                f"at head ({sites}); {_FIX}"
            )


def check_zero_dirs(
    tree: Path,
    base: str,
    pairs: Sequence[tuple[str, str]],
    failed: list[str],
    *,
    roots_of: RootsOf,
    gated_of: GatedOf,
    trees: Sequence[str],
    exempt: Collection[str],
) -> None:
    selected = sorted({_dir(p) for pair in pairs for p in pair})
    lock = _Lock(tree, base, failed, roots_of, gated_of, trees, exempt)
    if selected and lock.load():
        for directory in selected:
            lock.check(directory)


def _ancestors(directory: str) -> list[str]:
    parts = directory.split("/")
    return ["/".join(parts[:i]) for i in range(len(parts) - 1, 0, -1)]
