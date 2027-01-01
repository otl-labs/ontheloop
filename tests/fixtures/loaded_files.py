"""Which repository files a program loads: by its imports at any depth, and by watching one real run. Test-only."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The folders of this repository that the merge gate's code imports from, as run.py and merge_gate.py put them on sys.path.
TOPS = ("", "packages/ontheloop-py/src")
WATCH = """
import json, os, runpy, sys
opened = []
def seen(name, args):
    if name == "open" and isinstance(args[0], str | bytes):
        opened.append(os.path.abspath(os.fsdecode(args[0])))
sys.addaudithook(seen)
runner, report, *argv = sys.argv[1:]
sys.argv = [runner, *argv]
code = 0
try:
    runpy.run_path(runner, run_name="__main__")
except SystemExit as done:
    code = done.code
files = [str(m.__file__) for m in list(sys.modules.values()) if getattr(m, "__file__", None)]
with open(report, "w") as out:
    json.dump([code, opened + files], out)
"""


def _module_files(name: str) -> set[str]:
    """The repository files importing the dotted name loads: each package's __init__ and the module; none for a library."""
    parts, found = name.split("."), set()
    for top in TOPS:
        for depth in range(1, len(parts) + 1):
            base = Path(top, *parts[:depth])
            for rel in (base / "__init__.py", base.with_suffix(".py")):
                if (ROOT / rel).is_file():
                    found.add(rel.as_posix())
    return found


def _imports(rel: str) -> set[str]:
    """Every module a file names in an import, at any depth of its code."""
    names: set[str] = set()
    for node in ast.walk(ast.parse((ROOT / rel).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert not node.level and node.module, f"{rel} holds a relative import, which this reader does not follow"
            names |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
    return names


def closure(start: Iterable[str], modules: Iterable[str] = ()) -> set[str]:
    """The files reached from the start files, and from the named modules, by import."""
    seen: set[str] = set()
    todo = set(start) | {rel for name in modules for rel in _module_files(name)}
    while todo:
        rel = todo.pop()
        seen.add(rel)
        todo |= set().union(*(_module_files(name) for name in _imports(rel))) - seen
    return seen


def watched(
    runner: Path, argv: Sequence[str], *, root: Path, cwd: Path, env: Mapping[str, str], report: Path, stdin: str = ""
) -> tuple[int, set[str], str]:
    """(exit code, the files under root that one real run opens or imports, its output); caches and the venv left out."""
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", WATCH, str(runner), str(report), *argv],
        cwd=cwd,
        env=dict(env),
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert report.is_file(), done.stdout + done.stderr
    code, files = json.loads(report.read_text(encoding="utf-8"))
    ours = {Path(f) for f in files if f.startswith(f"{root}/") and "__pycache__" not in f and "/.venv/" not in f}
    return code or 0, {f.relative_to(root).as_posix() for f in ours if f.is_file()}, done.stdout + done.stderr
