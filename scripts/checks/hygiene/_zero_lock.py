"""The zero lock of validate_file_location_roots (rec-5941): a directory at zero stays at zero.

A directory is the parent directory of a core-tree .py file (non-recursive). A directory whose modules hold zero
module-location roots (or zero gated repository paths) at the diff base must hold zero of that kind at head, and so must
a new subdirectory under it (it takes the base totals of its nearest ancestor holding a core-tree .py at the base, within
the same tree). Derived from the diff base, no roster (Decision 187 cl.1). Each counter is locked on its own. This module
imports neither counter: the host injects roots_of and gated_of, so no import cycle forms.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from scripts.checks import _common

_PARSE_ERRORS = (SyntaxError, ValueError, RecursionError)
_FIX = "name the content through a path role, scripts.paths.contract, or for package data importlib.resources"


@dataclass
class _Counts:
    roots: list[tuple[str, int]]
    gated: list[tuple[str, int, str]]


def _git(root: Path, *args: str):  # type: ignore[no-untyped-def]
    return _common.run(["git", *args], cwd=str(root), capture_output=True)


def _lines(data: bytes) -> list[str]:
    return [p for p in data.decode("utf-8", errors="replace").split("\0") if p]


def _dir(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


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


def check_zero_dirs(
    tree: Path,
    base: str,
    pairs: Sequence[tuple[str, str]],
    failed: list[str],
    *,
    roots_of: Callable[[str], Sequence[int]],
    gated_of: Callable[[str, str, str], list[tuple[int, str]] | None],
    trees: Sequence[str],
    exempt: Collection[str],
) -> None:
    globs = [f"{t}/*.py" for t in trees]
    selected = sorted({_dir(p) for pair in pairs for p in pair})
    if not selected:
        return
    base_all = _listing(tree, failed, f"git ls-tree {base}", "ls-tree", "-r", "--name-only", "-z", base)
    changed = _listing(
        tree, failed, f"git diff against {base}", "diff", "-z", "--name-only", "--no-renames", base, "--", *globs
    )
    tracked = _listing(tree, failed, "tracked listing", "ls-files", "-z", "--", *globs)
    others = _listing(tree, failed, "untracked listing", "ls-files", "-z", "--others", "--exclude-standard", "--", *globs)
    if base_all is None or changed is None or tracked is None or others is None:
        return
    base_files = {p for p in base_all if _in_tree(p, trees)}
    head_files = {p for p in (*tracked, *others) if _in_tree(p, trees) and (tree / p).is_file()}
    touched = set(changed) | set(others)
    base_dirs = {_dir(p) for p in base_files}

    def read(rel: str, side: str) -> str | None:
        if side == "base" and rel in touched:
            shown = _git(tree, "show", f"{base}:{rel}")
            if shown.returncode != 0:
                failed.append(
                    f"zero lock: git show {base}:{rel} failed: {shown.stderr.decode('utf-8', errors='replace').strip()}"
                )
                return None
            return shown.stdout.decode("utf-8", errors="replace")
        return (tree / rel).read_text(encoding="utf-8", errors="replace")

    def count(rel: str, side: str) -> tuple[list[int], list[tuple[int, str]]] | None:
        text = read(rel, side)
        if text is None:
            return None
        try:
            roots = [] if rel in exempt else list(roots_of(text))
        except _PARSE_ERRORS:
            return None
        gated = gated_of(rel, text, side)
        return None if gated is None else (roots, gated)

    for directory in selected:
        base_dir = directory
        if directory not in base_dirs:
            top = _tree_of(directory, trees)
            parents = [a for a in _ancestors(directory) if _tree_of(a, trees) == top]
            base_dir = next((a for a in parents if a in base_dirs), "")
            if not base_dir:
                continue
        base_set = {p for p in base_files if _dir(p) == base_dir}
        head_set = {p for p in head_files if _dir(p) == directory}
        base_total = _Counts([], [])
        head_total = _Counts([], [])
        for rel in sorted(base_set | head_set):
            sides: dict[str, tuple[list[int], list[tuple[int, str]]] | None] = {}
            if rel in base_set:
                sides["base"] = count(rel, "base")
            if rel in head_set:
                sides["head"] = count(rel, "head")
            if any(v is None for v in sides.values()):
                continue
            for side, total in (("base", base_total), ("head", head_total)):
                found = sides.get(side)
                if found is not None:
                    total.roots += [(rel, n) for n in found[0]]
                    total.gated += [(rel, n, lit) for n, lit in found[1]]
        if not base_total.roots and head_total.roots:
            sites = ", ".join(f"{p}:{n}" for p, n in head_total.roots)
            failed.append(
                f"zero lock: {directory} held no module-location roots at the base and holds {len(head_total.roots)} at head "
                f"({sites}); {_FIX}"
            )
        if not base_total.gated and head_total.gated:
            sites = ", ".join(f"{p}:{n} {lit}" for p, n, lit in head_total.gated)
            failed.append(
                f"zero lock: {directory} held no gated repository paths at the base and holds {len(head_total.gated)} at head "
                f"({sites}); {_FIX}"
            )


def _ancestors(directory: str) -> list[str]:
    parts = directory.split("/")
    return ["/".join(parts[:i]) for i in range(len(parts) - 1, 0, -1)]
