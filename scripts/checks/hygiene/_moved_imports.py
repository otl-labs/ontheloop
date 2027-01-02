"""No changed file gains a use of a module's old name after its move into ontheloop (Decision 292 cl.5; rec-7811).

MOVES names each moved module that still has importers under its old name, its new name, the day the old one goes and the
name of its alias test, the one file that keeps the old name.
A leg of validate_file_location_roots: per changed .py file, at head and at the base, it counts what `sites` finds, and the
count may only fall. So there is no list of files still to move: each file is held to its own base, and a file with none,
a new one included, stays at none. move_imports.py rewrites a file with the same `sites`.

Blind spots: a relative import, an old name built from parts at run time, and `import scripts` followed by attribute access
on the moved module.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Move:
    folder: str
    new: str
    alias_until: str
    alias_test: str

    @property
    def old(self) -> str:
        return self.folder.replace("/", ".")


MOVES: tuple[Move, ...] = (Move("scripts/paths", "ontheloop.paths", "2027-02-15", "test_paths_alias.py"),)


def names(new: str) -> tuple[str, ...]:
    """The new name and each old one that still leads to it."""
    return (new, *(move.old for move in MOVES if move.new == new))


def _used(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and not node.level and node.module:
        return [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value] if re.fullmatch(r"\w+(\.\w+)+", node.value) else []
    return []


def sites(text: str, moves: Sequence[Move] | None = None) -> list[tuple[int, Move]]:
    """(line, move) per import statement or whole dotted-name string that uses an old name; `import scripts` then
    attribute access is not seen."""
    moves = MOVES if moves is None else moves
    text = text.removeprefix("\ufeff")
    # an escape or a compatibility character spells a name that the text does not hold as written
    if text.isascii() and "\\" not in text and not any(move.folder.rpartition("/")[2] in text for move in moves):
        return []
    found = [
        (getattr(node, "lineno", 0), move)
        for node in ast.walk(ast.parse(text))
        if (used := _used(node))
        for move in moves
        if any(name == move.old or name.startswith(f"{move.old}.") for name in used)
    ]
    return sorted(found, key=lambda site: site[0])


def _count(text: str) -> int | None:
    try:
        return len(sites(text))
    except (SyntaxError, ValueError):
        return None


def check_moved_imports(
    tree: Path, pairs: Iterable[tuple[str | None, str | None]], base_text: Callable[[str], str | None], failed: list[str]
) -> None:
    """Add a finding per file that uses an old name more often than at the base; pairs are (base path, head path)."""
    kept = {move.alias_test for move in MOVES}
    for old, new in pairs:
        if new is None or Path(new).name in kept or not (tree / new).is_file():
            continue
        text = (tree / new).read_text(encoding="utf-8", errors="replace")
        head = _count(text)
        if not head:
            continue
        before = _count((base_text(old) if old else None) or "") or 0
        if head > before:
            found = sites(text)
            lines = ", ".join(str(line) for line, _ in found)
            homes = ", ".join(sorted({f"{move.old} is now {move.new}" for _, move in found}))
            failed.append(
                f"{new}: uses of a moved module's old name rose from {before} to {head} (lines {lines}); {homes}. "
                f"Run bin/venv-python -m scripts.checks.hygiene.move_imports {new}"
            )
