"""Rewrite imports of a module's old name after its move into the ontheloop package (Decision 292 cl.5).

    bin/venv-python -m scripts.checks.hygiene.move_imports PATH...          rewrite the tracked .py files
    bin/venv-python -m scripts.checks.hygiene.move_imports --check PATH...  list what is left

A second run changes nothing. Either way it exits 1 while a use is left. What counts as a use, and which modules moved: the
import ban's own `sites` and MOVES (scripts/checks/hygiene/_moved_imports.py).
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

from ontheloop.paths import current
from scripts.checks.hygiene._moved_imports import MOVES, sites


def rewritten(text: str) -> str:
    """text with every old name replaced, apart from `from scripts import other, paths`, which `sites` still reports."""
    for move in MOVES:
        old, new = re.escape(move.old), move.new
        (old_parent, _, name), new_parent = move.old.rpartition("."), new.rpartition(".")[0]
        text = re.sub(
            rf"^(\s*)from {re.escape(old_parent)} import {name}\b(?!\s*,)",
            rf"\1from {new_parent} import {name}",
            text,
            flags=re.M,
        )
        text = re.sub(rf"^(\s*(?:from|import) ){old}\b", rf"\g<1>{new}", text, flags=re.M)
        text = re.sub(rf"""(["']){old}(?=[.\w]*\1)""", rf"\g<1>{new}", text)
        text = re.sub(rf"(?<![\w.\"'/]){old}(?=\.\w)", new, text)
    return text


def _files(root: Path, places: Sequence[str]) -> Iterator[Path]:
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--", *places], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8"
    )
    kept = {move.alias_test for move in MOVES}
    yield from (root / rel for rel in listing.stdout.split("\0") if rel.endswith(".py") and Path(rel).name not in kept)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    check = "--check" in args
    places = [arg for arg in args if arg != "--check"]
    if not places:
        print(__doc__)
        return 2
    root = current().project_root
    changed: list[str] = []
    for path in () if check else _files(root, places):
        text = path.read_text(encoding="utf-8")
        if sites(text) and (new := rewritten(text)) != text:
            path.write_text(new, encoding="utf-8")
            changed.append(str(path))
    if changed:
        subprocess.run([sys.executable, "-m", "ruff", "check", "-q", "--select", "I", "--fix", *changed], cwd=root, check=True)
        subprocess.run([sys.executable, "-m", "ruff", "format", "-q", *changed], cwd=root, check=True)
    left = [(path, line) for path in _files(root, places) for line, _ in sites(path.read_text(encoding="utf-8"))]
    for path, line in left:
        print(f"{path.relative_to(root)}:{line}")
    print(f"{len(changed)} files rewritten, {len(left)} uses of an old name left in {len({path for path, _ in left})} files")
    return 1 if left else 0


if __name__ == "__main__":
    raise SystemExit(main())
