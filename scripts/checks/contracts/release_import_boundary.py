"""Shipped code never imports repository_only code (rec-5814; release-boundary audit RB-04).

An edge is one import from a module whose release-classification row names a shipping bucket (a bucket row, a candidate,
or a split with a shipping part) to a module whose row is repository_only. Imports inside functions and type-checking
imports count. The importers are the modules of the import-linter root packages plus every other Python file whose row
ships (.claude/hooks/, packages/), wherever it lies, so a shipped file outside the roots is read and never passed over.
The targets are likewise every repository_only Python file: what the linter's graph does not hold is found by reading
each shipped file, where a name may also resolve beside or above the file, as it does when a script runs.

Loading a module also runs the __init__.py of every package above it, so each of those is judged with the module: when
the imported module is not repository_only itself, the edge names the nearest package above it whose __init__.py is
repository_only and holds a statement besides a docstring. The packages above a shipped module are judged the same way
as its own imports. An __init__.py with no such statement runs nothing and is no edge from above (rec-6895).

Edges already there are not listed anywhere: they are read from the diff base, each commit judged under its own table
(Decision 187 cl.1's shape), so the set only shrinks and nothing can go stale. A new edge passes only when it takes the
place of one base edge that this change removes, where each end is the same module, a git-detected move of it, or a
module inside the package it became. One base edge pays for one new edge.

Not seen here: a module loaded by a string (a _manifest.py module= field, importlib.import_module; rec-6720), and an edge
to a split or candidate module (rec-5820, rec-5815). The edges already there are rec-6718's. Direct edges suffice: a
chain from shipped code to repository_only code always holds one, since split and candidate modules count as importers.

CLI: python -m scripts.checks.contracts.release_import_boundary --list
"""

from __future__ import annotations

import argparse
import ast
import configparser
import io
import json
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

from scripts.checks import _common, registry
from scripts.checks._source_roots import SourceRoot, declared_source_roots, import_bases, module_stem, path_to_module
from scripts.checks._testpaths import PYPROJECT_REL
from scripts.checks.contracts import release_table
from scripts.checks.deps.validate_vendor_sdk_boundary import _modname, _moves

REPOSITORY_ONLY = "repository_only"
LINTER_REL = ".importlinter"
FIX = (
    "move what both sides need into a shipping module, pass it in as an argument, or, if adopters need the imported module "
    "too, classify it as shipping in the same change once it imports no repository_only module itself"
)
_GRAPH_SCRIPT = """
import json, sys
bases, roots = json.loads(sys.argv[1]), json.loads(sys.argv[2])
sys.path[:0] = bases
import grimp
g = grimp.build_graph(*roots, cache_dir=None)
json.dump({m: sorted(g.find_modules_directly_imported_by(m)) for m in sorted(g.modules)}, sys.stdout)
"""
Edge = tuple[str, str]


class BoundaryError(Exception):
    """A side of the comparison that cannot be read; the check fails and never skips."""


@dataclass(frozen=True)
class Side:
    imports: dict[str, list[str]]
    edges: frozenset[Edge]
    packages: frozenset[str]
    files: frozenset[str]
    roots: tuple[SourceRoot, ...]


def _ships(row: release_table.Row | None) -> bool:
    if row is None:
        return False
    return any(b != REPOSITORY_ONLY for b in (row.parts or (row.bucket,)))


def _root_packages(tree: Path) -> tuple[SourceRoot, ...]:
    """The import-linter roots of one tree, each at its declared source root, else at the top of the tree."""
    cfg = configparser.ConfigParser()
    cfg.read_string((tree / LINTER_REL).read_text(encoding="utf-8"))
    declared = {r.name: r for r in declared_source_roots(tree).roots}
    return tuple(declared.get(n, SourceRoot(n)) for n in cfg.get("importlinter", "root_packages").split())


def _module_file(tree: Path, module: str, roots: tuple[SourceRoot, ...]) -> str:
    rel = module_stem(module, roots)
    return f"{rel}/__init__.py" if (tree / rel / "__init__.py").is_file() else f"{rel}.py"


def _graph(tree: Path, roots: tuple[SourceRoot, ...]) -> dict[str, list[str]]:
    missing = [r.directory for r in roots if not (tree / r.directory / "__init__.py").is_file()]
    if missing:
        raise BoundaryError(f"root package(s) {missing} of {LINTER_REL} are undeclared and not at the top of the tree")
    bases, names = json.dumps(import_bases(tree, roots)), json.dumps([r.name for r in roots])
    argv = [sys.executable, "-I", "-c", _GRAPH_SCRIPT, bases, names]
    run = subprocess.run(argv, cwd=tree, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if run.returncode != 0:
        raise BoundaryError(f"the import graph could not be built: {(run.stderr.strip().splitlines() or ['no output'])[-1]}")
    return json.loads(run.stdout)


def _file_imports(tree: Path, rel: str, names: dict[str, str]) -> set[str]:
    """The modules of this tree that one file imports; an absolute name may also resolve beside or above the file."""
    package = Path(rel).parent.parts
    above = [".".join(package[:i]) for i in range(len(package), 0, -1)]

    def resolve(name: str, absolute: bool) -> str | None:
        tries = [name, *(f"{prefix}.{name}" for prefix in above)] if absolute else [name]
        return next((names[t] for t in tries if t in names), None)

    found: set[str | None] = set()
    for node in ast.walk(ast.parse((tree / rel).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {resolve(a.name, True) for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            parents = package[: len(package) - node.level + 1] if node.level else ()
            module = ".".join([*parents, *([node.module] if node.module else [])])
            absolute = not node.level
            found |= {resolve(f"{module}.{a.name}", absolute) or resolve(module, absolute) for a in node.names}
    return {f for f in found if f is not None}


def _above(node: str) -> list[str]:
    """The packages above one module, nearest first: dotted names inside the roots, __init__.py paths outside them."""
    if "/" not in node:
        parts = node.split(".")
        return [".".join(parts[:i]) for i in range(len(parts) - 1, 0, -1)]
    path = PurePosixPath(node)
    held = path.parent if path.name == "__init__.py" else path
    return [f"{d.as_posix()}/__init__.py" for d in held.parents if d.as_posix() != "."]


def _runs_code(init: Path) -> bool:
    body = ast.parse(init.read_text(encoding="utf-8-sig")).body
    return any(
        not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str)) for s in body
    )


def _python_files(root: Path) -> list[str]:
    listed = _common.run(["git", "ls-files", "-zco", "--exclude-standard", "--", "*.py"], capture_output=True, cwd=root)
    if listed.returncode != 0:
        raise BoundaryError("the Python files cannot be listed")
    return sorted({f for f in listed.stdout.decode("utf-8").split("\0") if f and (root / f).is_file()})


def read_side(tree: Path, files: Iterable[str] | None = None) -> Side:
    """The imports and the shipped -> repository_only edges of one tree, under that tree's own table."""
    try:
        table = release_table.load(tree / release_table.CONTRACT_REL)
        roots = _root_packages(tree)
        graph = _graph(tree, roots)
        held = _python_files(tree) if files is None else list(files)
        nodes = {_node(f, roots): f for f in held}
        names = {_modname(f): n for n, f in nodes.items()} | {m: m for m in graph}
        where = nodes | {m: _module_file(tree, m, roots) for m in graph}
        rows = {n: table.resolve(f) for n, f in where.items()}
        closed = {m for m, r in rows.items() if r is not None and r.kind == "bucket" and r.bucket == REPOSITORY_ONLY}
        inits = {m for m in closed if PurePosixPath(where[m]).name == "__init__.py" and _runs_code(tree / where[m])}
        linted = frozenset(graph)
        for node, rel in nodes.items():
            if _ships(rows[node]):
                found = _file_imports(tree, rel, names)
                graph[node] = sorted(set(graph[node]) | (found - linted)) if node in linted else sorted(found)
    except (OSError, ValueError, SyntaxError, yaml.YAMLError, configparser.Error) as exc:
        raise BoundaryError(f"{type(exc).__name__}: {exc}") from exc

    def above(node: str) -> str | None:
        return next((p for p in _above(node) if p in inits), None)

    loads = {m: [above(m), *(t if t in closed else above(t) for t in ts)] for m, ts in graph.items() if _ships(rows[m])}
    edges = frozenset((m, t) for m, found in loads.items() for t in found if t is not None)
    packages = frozenset(m for m in graph if (tree / module_stem(m, roots) / "__init__.py").is_file())
    return Side(graph, edges, packages, frozenset(held), roots)


def _base_side(root: Path, base: str) -> Side:
    shown = _common.run(["git", "show", f"{base}:{LINTER_REL}"], capture_output=True, cwd=root)
    if shown.returncode != 0:
        raise BoundaryError(f"{LINTER_REL} cannot be read")
    wanted = [":(glob)**/*.py", LINTER_REL, release_table.CONTRACT_REL]
    rows = _common.run(["git", "cat-file", "-e", f"{base}:{release_table.ROWS_REL}"], capture_output=True, cwd=root)
    if rows.returncode == 0:
        wanted.append(release_table.ROWS_REL)
    packed = _common.run(["git", "archive", "--format=tar", base, "--", *wanted], capture_output=True, cwd=root)
    if packed.returncode != 0:
        raise BoundaryError("the tree cannot be exported")
    declared = _common.run(["git", "show", f"{base}:{PYPROJECT_REL}"], capture_output=True, cwd=root)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(fileobj=io.BytesIO(packed.stdout), mode="r:") as tar:
                tar.extractall(tmp, filter="data")
            tree = Path(tmp).resolve()
            (tree / PYPROJECT_REL).write_bytes(declared.stdout)
            return read_side(tree, sorted(f.relative_to(tree).as_posix() for f in tree.rglob("*.py")))
    except (tarfile.TarError, OSError) as exc:
        raise BoundaryError(f"the tree cannot be unpacked: {type(exc).__name__}: {exc}") from exc


def _replaced(node: str, head: Side, base: Side) -> set[str]:
    """The base modules whose file gave way to a package that holds this node, wherever the file lies."""
    stem = node if "/" in node else module_stem(node, head.roots)
    above = [stem, *(p.as_posix() for p in PurePosixPath(stem).parents)]
    old = [d for d in above if f"{d}.py" in base.files - head.files and f"{d}/__init__.py" in head.files - base.files]
    return {_node(f"{d}.py", base.roots) for d in old}


def unfunded(head: Side, base: Side, moves: Iterable[tuple[str, str]]) -> list[Edge]:
    """Head edges that neither the base holds nor a removed base edge pays for."""
    sources: dict[str, set[str]] = {}
    for old, new in moves:
        sources.setdefault(_node(new, head.roots), set()).add(_node(old, base.roots))

    def origins(node: str) -> list[str]:
        parts = node.split(".")
        above = {".".join(parts[:i]) for i in range(1, len(parts) + 1)}
        became = {p for p in above if p in base.imports and p not in base.packages and p in head.packages}
        return [node, *sorted((sources.get(node, set()) | became | _replaced(node, head, base)) - {node})]

    gone, out = set(base.edges - head.edges), []
    for importer, target in sorted(head.edges - base.edges):
        payer = next((e for e in ((a, b) for a in origins(importer) for b in origins(target)) if e in gone), None)
        if payer is None:
            out.append((importer, target))
        else:
            gone.remove(payer)
    return out


def _node(path: str, roots: Iterable[SourceRoot]) -> str:
    return path_to_module(path, roots) or path


@registry.register("validate_release_import_boundary", owner="platform")
def validate_release_import_boundary(failed: list[str], root: Path | None = None) -> None:
    """Fail when shipped code gains an import of repository_only code against the diff base (rec-5814)."""
    print("\n=== Shipped code imports no repository_only code (rec-5814) ===")
    name = "Release import boundary"
    root = (root or _common.ROOT).resolve()
    try:
        head = read_side(root)
    except BoundaryError as exc:
        failed.append(f"{name}: this tree: {exc}")
        registry.skipped("this tree cannot be read")
        return
    registry.examined(len(head.imports), unit="modules")
    try:
        base = _common.status_diff_base(root=root)
    except RuntimeError as exc:
        failed.append(f"{name}: no usable diff base: {exc}")
        return
    if base is None:
        failed.append(f"{name}: no diff base resolves, so new imports cannot be told from old ones; run git fetch origin main")
        return
    try:
        before = _base_side(root, base)
    except BoundaryError as exc:
        failed.append(f"{name}: diff base {base}: {exc}")
        return
    moves, error = _moves(root, base) if head.edges - before.edges else ([], None)
    if error:
        failed.append(f"{name}: move detection failed: {error}; a new import cannot be told from a moved one")
        return
    new = unfunded(head, before, moves)
    for importer, target in new:
        failed.append(f"{name}: {importer} ships but imports {target}, which is repository_only; {FIX}")
        print(f"  FAIL: {importer} -> {target}")
    print(f"  {len(head.edges)} such import(s) remain, {len(before.edges)} at the base; list them with --list")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_import_boundary")
    parser.add_argument("--list", action="store_true", required=True, help="print every remaining edge")
    parser.parse_args(argv)
    edges = read_side(_common.ROOT).edges
    for importer, target in sorted(edges, key=lambda e: (e[1], e[0])):
        print(f"{target} <- {importer}")
    print(f"{len(edges)} edge(s), {len(Counter(t for _, t in edges))} repository_only module(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
