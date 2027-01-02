"""Repository-path literals in shipping modules (rec-5573; release-boundary audit RB-02), the third counter of
validate_file_location_roots.

A shipping module is a tracked .py file under TREES whose own release-classification row is a core_engine or
optional_profile bucket (or a candidate row naming either). Its quoted repository paths are classified by target and
gated unless the target ships as code; a structural-assumptions row's ``paths`` may excuse a literal at a location an
adopter cannot reconfigure (EXTERNAL_PATHS). A string that is a contract's bare file name, as contract() and its
siblings take it, is a site of its own form; one of a contract that does not ship counts with the gated paths, so a
module may turn a quoted path into a name but not gain a read. Pure AST: no regex over source text.
"""

from __future__ import annotations

import ast
import functools
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

import yaml

from ontheloop.paths import CONTRACTS_REL
from scripts.checks import _common
from scripts.checks.contracts import _structural_assumptions, release_table

TREES = ("scripts", "src", ".claude/hooks", "packages/ontheloop-py/src")
GLOBS = tuple(f"{tree}/*.py" for tree in TREES)
PACKAGE_DIR = "packages/ontheloop-py/src/ontheloop/"
SHIP = frozenset({"core_engine", "optional_profile"})
UNSHIPPED_CONTRACT = "unshipped-contract"
_CONTRACT_SHIPS = SHIP | {"release_schema_defaults"}
EXTERNAL_PATHS = (
    ".github/",
    ".claude/",
    ".gitignore",
    ".gitattributes",
    ".pre-commit-config.yaml",
    "pyproject.toml",
    "AGENTS.md",
    "CLAUDE.md",
)
_SINKS = frozenset({"print", "warning", "error", "info", "debug", "exception", "critical"})
_CTORS = frozenset({"Path", "PurePath"})
_PLAIN = {**{f"pathlib.{name}": name for name in _CTORS}, "os.path.join": "os.path.join", "posixpath.join": "posixpath.join"}
LOAD_ERRORS = (ValueError, OSError, KeyError, TypeError, yaml.YAMLError)
REMEDY = (
    "name it through ontheloop.paths.role and add the role to the package's paths/roles.yaml (ontheloop/paths/roles.yaml when "
    "no shipping code asks for it); for a location an adopter cannot reconfigure, a structural-assumptions.yaml row whose "
    "paths names it; a release_schema_defaults target is a release role; a core_engine or optional_profile non-code "
    "target is package data read through importlib.resources (Decision 292 cl.7); "
    "a contract that does not ship is not read by code that does"
)


@dataclass(frozen=True)
class Site:
    line: int
    literal: str
    form: str
    bucket: str
    gated: bool


@dataclass(frozen=True)
class AssumptionRow:
    id: str
    location: str
    paths: tuple[str, ...]


def _bucket(row: release_table.Row | None) -> str:
    if row is None:
        return "unclassified"
    if row.kind == "bucket" and row.bucket:
        return row.bucket
    return row.kind if row.kind == "split" else f"candidate:{row.bucket}"


def _ships(row: release_table.Row | None) -> bool:
    if row is None:
        return False
    return bool(SHIP & set(row.parts)) if row.kind == "split" else row.bucket in SHIP


def _shipping_module(table: release_table.Table, path: str) -> bool:
    if not path.endswith(".py") or not any(path.startswith(tree + "/") for tree in TREES):
        return False
    row = table.resolve(path)
    return row is not None and row.kind != "split" and row.bucket in SHIP


def _ancestors(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


class Index:
    """The tracked set of one commit (or the working tree) under one release table."""

    def __init__(self, tracked: Iterable[str], table: release_table.Table) -> None:
        self.table = table
        self.files = set(tracked)
        self.dirs = {a for f in self.files for a in _ancestors(f)}
        self.code_dirs = {a for f in self.files if f.endswith(".py") and _ships(table.resolve(f)) for a in _ancestors(f)}

    def admit(self, literal: str, chained: bool) -> tuple[str, bool] | None:
        s = literal[2:] if literal.startswith("./") else literal
        s = s[:-1] if s.endswith("/") else s
        if not s or any(c.isspace() for c in s) or "{" in s or "://" in s or s.startswith("/") or ".." in s.split("/"):
            return None
        wild = [i for i, c in enumerate(s) if c in "*?["]
        if wild:
            lead = s[: wild[0]]
            lead_dir = lead.rsplit("/", 1)[0] if "/" in lead else ""
            return (s, True) if lead_dir and lead_dir in self.dirs else None
        if s not in self.files and s not in self.dirs:
            return None
        if "/" not in s and not chained and not ("." in s and s in self.files):
            return None
        return s, False

    def _contract(self, line: int, name: str, manifest: bool) -> Site | None:
        path = f"{CONTRACTS_REL}/{name}"
        if path not in self.files:
            return None
        row = self.table.resolve(path)
        ships = row is not None and bool({row.bucket, *row.parts} & _CONTRACT_SHIPS)
        return Site(line, path, "manifest" if manifest else "contract" if ships else UNSHIPPED_CONTRACT, _bucket(row), False)

    def site(self, line: int, literal: str, chained: bool, manifest: bool) -> Site | None:
        found = self.admit(literal, chained)
        if found is None:
            return self._contract(line, literal, manifest)
        s, glob = found
        if glob:
            wild = min(i for i, c in enumerate(s) if c in "*?[")
            lead_dir = s[:wild].rsplit("/", 1)[0]
            return Site(line, s, "manifest" if manifest else "glob", _bucket(self.table.resolve(lead_dir + "/")), False)
        is_file = s in self.files
        row = self.table.resolve(s if is_file else s + "/")
        ships = (s.endswith(".py") and _ships(row)) if is_file else s in self.code_dirs
        return Site(line, s, "manifest" if manifest else "path", _bucket(row), not manifest and not ships)


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    return f"{_dotted(node.value)}.{node.attr}" if isinstance(node, ast.Attribute) else ""


def parse(text: str) -> ast.Module | None:
    """A module's tree, each path constructor and os.path join under its plain name however imported; None when unparseable."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound |= {a.asname: a.name for a in node.names if a.asname}
        elif isinstance(node, ast.ImportFrom) and not node.level:
            bound |= {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            head, dot, rest = _dotted(node.func).partition(".")
            plain = _PLAIN.get(bound.get(head, head) + dot + rest)
            if plain is not None:
                node.func = ast.parse(plain, mode="eval").body
    return tree


def _call_name(node: ast.Call) -> str:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _operands(node: ast.expr, nested: bool = False) -> list[ast.expr] | None:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = _operands(node.left, True)
        return (left if left is not None else [node.left]) + [node.right]
    if not isinstance(node, ast.Call):
        return None
    name, func = _call_name(node), node.func
    if name in _CTORS and isinstance(func, ast.Name):
        return list(node.args) if len(node.args) >= 2 or (nested and node.args) else None
    if name == "joinpath" and isinstance(func, ast.Attribute):
        return [func.value, *node.args]
    if name == "join" and isinstance(func, ast.Attribute) and ast.unparse(func.value) in ("os.path", "posixpath"):
        return list(node.args) if len(node.args) >= 2 else None
    return None


def _is_str(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and _is_str(first.value):
                ids.add(id(first.value))
    return ids


def path_sites(text: str, tracked: Index | Iterable[str], table: release_table.Table) -> list[Site] | None:
    """Every repository-path literal in one module's source; None when the text does not parse."""
    index = tracked if isinstance(tracked, Index) else Index(tracked, table)
    found = _literals(text)
    return None if found is None else [s for lit in found if (s := index.site(*lit)) is not None]


@functools.lru_cache(maxsize=4096)
def _literals(text: str) -> tuple[tuple[int, str, bool, bool], ...] | None:
    """Each (line, literal, chained, manifest) path_sites asks the index about; the text alone decides them."""
    tree = parse(text)
    if tree is None:
        return None
    docs = _docstring_ids(tree)
    sites: list[tuple[int, str, bool, bool]] = []

    def add(line: int, literal: str, chained: bool, manifest: bool) -> None:
        sites.append((line, literal, chained, manifest))

    def visit(node: ast.AST, manifest: bool) -> None:
        if isinstance(node, (ast.Raise, ast.Assert, ast.JoinedStr)):
            return
        if isinstance(node, ast.Call) and _call_name(node) in _SINKS:
            for kw in node.keywords:
                visit(kw.value, manifest)
            return
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str) and id(node) not in docs:
                add(node.lineno, node.value, False, manifest)
            return
        ops = _operands(node) if isinstance(node, (ast.BinOp, ast.Call)) else None
        if ops is not None and len(ops) >= 2:
            start = 0 if _is_str(ops[0]) else 1
            run: list[str] = []
            for op in ops[start:]:
                if not _is_str(op):
                    break
                run.append(op.value.strip("/"))  # type: ignore[attr-defined]
            if run:
                add(getattr(node, "lineno", 0), "/".join(p for p in run if p), True, manifest)
            for op in ops:
                if not _is_str(op):
                    visit(op, manifest)
            return
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.keyword):
                visit(child.value, manifest or child.arg == "pre_globs")
            else:
                visit(child, manifest)

    visit(tree, False)
    return tuple(sites)


def _covers(row: AssumptionRow, module: str) -> bool:
    loc = row.location.rstrip("/")
    return module == loc or module.startswith(loc + "/")


def _entry_excuses(entry: str, literal: str) -> bool:
    if entry.endswith("/"):
        return literal == entry.rstrip("/") or literal.startswith(entry)
    return literal == entry


def excused(module: str, site: Site, rows: Sequence[AssumptionRow]) -> bool:
    return any(_covers(r, module) and any(_entry_excuses(e, site.literal) for e in r.paths) for r in rows)


def _load_rows(root: Path) -> list[AssumptionRow]:
    if not (root / "docs/contracts/structural-assumptions.yaml").is_file():
        return []
    out: list[AssumptionRow] = []
    for raw in _structural_assumptions.load_structural_assumptions(root):
        paths = raw.get("paths")
        if paths:
            out.append(AssumptionRow(str(raw["id"]), str(raw["location"]), tuple(str(p) for p in paths)))
    return out


def _load(root: Path) -> tuple[release_table.Table, list[AssumptionRow], Index] | None:
    """The head table, rows and Index; a deletion that is not committed yet is out of the Index, as it is once committed."""
    if not (root / release_table.CONTRACT_REL).is_file():
        return None
    table = release_table.load(root / release_table.CONTRACT_REL)
    gone = _git(root, "ls-files", "-z", "--deleted")
    if gone.returncode != 0:
        raise ValueError(f"git ls-files --deleted failed: {_text(gone.stderr).strip()}")
    deleted = set(_text(gone.stdout).split("\0"))
    return table, _load_rows(root), Index((p for p in release_table.tracked_paths(root) if p not in deleted), table)


def _modules(root: Path, index: Index) -> list[str]:
    """Shipping modules to read, less links that lead to no file. One a sparse checkout left out stays and fails to read."""
    shipping = (m for m in sorted(index.files) if _shipping_module(index.table, m))
    return [m for m in shipping if (root / m).is_file() or not (root / m).is_symlink()]


def _read(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8", errors="replace")


def _gated(module: str, sites: list[Site], rows: Sequence[AssumptionRow]) -> list[Site]:
    return [s for s in sites if s.gated and not excused(module, s, rows)]


def _counted(module: str, sites: list[Site], rows: Sequence[AssumptionRow]) -> list[Site]:
    """What the diff total holds: the gated paths, and the reads by name of a contract that does not ship."""
    return _gated(module, sites, rows) + [s for s in sites if s.form == UNSHIPPED_CONTRACT]


def _shown(module: str, sites: Iterable[Site]) -> list[str]:
    return [f"{module}:{s.line} {s.literal} ({s.bucket})" for s in sites]


def _row_shape_findings(rows: Sequence[AssumptionRow], index: Index, failed: list[str]) -> None:
    for row in rows:
        loc = row.location.rstrip("/")
        if loc not in index.files and loc not in index.dirs:
            failed.append(f"repository paths: {row.id} has paths but its location {row.location!r} is not a repository path")
        for entry in row.paths:
            if not any(entry == e or (e.endswith("/") and entry.startswith(e)) for e in EXTERNAL_PATHS):
                failed.append(
                    f"repository paths: {row.id} paths entry {entry!r} is outside the externally dictated locations "
                    f"{', '.join(EXTERNAL_PATHS)}; ordinary content is named through a path role"
                )


def _stale_findings(root: Path, index: Index, rows: Sequence[AssumptionRow], failed: list[str]) -> None:
    modules = _modules(root, index)
    for row in rows:
        seen: list[Site] = []
        for module in modules:
            if _covers(row, module):
                seen += path_sites(_read(root, module), index, index.table) or []
        for entry in row.paths:
            if not any(_entry_excuses(entry, s.literal) for s in seen):
                failed.append(
                    f"repository paths: {row.id} paths entry {entry!r} excuses no literal in a shipping module under "
                    f"{row.location} (stale exemption: remove it)"
                )


def _package_findings(root: Path, index: Index, rows: Sequence[AssumptionRow], failed: list[str]) -> int:
    modules = [m for m in _modules(root, index) if m.startswith(PACKAGE_DIR)]
    for module in modules:
        found = _counted(module, path_sites(_read(root, module), index, index.table) or [], rows)
        if found:
            failed.append(
                "repository paths: the ontheloop package must hold no gated repository path, and no read by name of a "
                f"contract that does not ship: {'; '.join(_shown(module, found))}; {REMEDY}"
            )
    return len(modules)


def _git(root: Path, *args: str):  # type: ignore[no-untyped-def]
    return _common.run(["git", *args], cwd=str(root), capture_output=True)


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _pairs(root: Path, base: str, failed: list[str]) -> list[tuple[str | None, str | None]] | None:
    """(base path, head path) per changed .py under TREES; None marks an absent side."""
    diff = _git(root, "diff", "-z", "--name-status", "-M", base, "--", *GLOBS)
    if diff.returncode != 0:
        failed.append(f"repository paths: git diff against {base} failed: {_text(diff.stderr).strip()}")
        return None
    tokens = [t for t in _text(diff.stdout).split("\0") if t]
    pairs: list[tuple[str | None, str | None]] = []
    i = 0
    while i < len(tokens):
        status = tokens[i][0]
        if status in ("R", "C"):
            pairs.append((tokens[i + 1] if status == "R" else None, tokens[i + 2]))
            i += 3
            continue
        path = tokens[i + 1]
        pairs.append((path if status != "A" else None, path if status != "D" else None))
        i += 2
    listing = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *GLOBS)
    if listing.returncode != 0:
        failed.append(f"repository paths: untracked listing failed: {_text(listing.stderr).strip()}")
        return None
    pairs.extend((None, p) for p in _text(listing.stdout).split("\0") if p)
    return pairs


def _ratchet(root: Path, base: str, head: Index, rows: Sequence[AssumptionRow], failed: list[str]) -> int:
    pairs = _pairs(root, base, failed)
    tree = _git(root, "ls-tree", "-r", "--name-only", "-z", base)
    if pairs is None:
        return 0
    if tree.returncode != 0:
        failed.append(f"repository paths: git ls-tree {base} failed: {_text(tree.stderr).strip()}")
        return 0
    old_index = Index((p for p in _text(tree.stdout).split("\0") if p), head.table)
    base_total = head_total = scanned = 0
    where: list[str] = []
    for old, new in pairs:
        head_sites: list[Site] = []
        base_sites: list[Site] = []
        if new is not None and (root / new).is_file() and _shipping_module(head.table, new):
            parsed = path_sites(_read(root, new), head, head.table)
            if parsed is None:
                continue
            head_sites = _counted(new, parsed, rows)
            scanned += 1
        if old is not None and _shipping_module(head.table, old):
            shown = _git(root, "show", f"{base}:{old}")
            if shown.returncode != 0:
                failed.append(f"repository paths: git show {base}:{old} failed: {_text(shown.stderr).strip()}")
                continue
            parsed = path_sites(_text(shown.stdout), old_index, head.table)
            if parsed is None:
                continue
            base_sites = _counted(old, parsed, rows)
        head_total += len(head_sites)
        base_total += len(base_sites)
        where += _shown(new or "", head_sites)
    if head_total > base_total:
        failed.append(
            f"repository paths: the diff's gated repository paths, and reads by name of a contract that does not ship, in "
            f"shipping modules rose from {base_total} to {head_total} ({'; '.join(where)}); {REMEDY}"
        )
    return scanned


def none_gated(_module: str, _text: str, _side: str) -> list[tuple[int, str]]:
    return []


def gated_counter(root: Path, base: str) -> Callable[[str, str, str], list[tuple[int, str]] | None]:
    """The per-module gated path count, which the zero lock holds: gated_of(module, text, side) -> [(line, literal)].

    side is "base" or "head" (each with its own tracked set; head's table and rows); [] for a module that does not ship
    or when nothing classifies; None when the text does not parse. Raises one of LOAD_ERRORS when the count cannot be made,
    never a count of zero.
    """
    loaded = _load(root)
    if loaded is None:
        return none_gated
    tree = _git(root, "ls-tree", "-r", "--name-only", "-z", base)
    if tree.returncode != 0:
        raise ValueError(f"git ls-tree {base} failed: {_text(tree.stderr).strip()}")
    table, rows, head = loaded
    old = Index((p for p in _text(tree.stdout).split("\0") if p), table)

    def gated_of(module: str, text: str, side: str) -> list[tuple[int, str]] | None:
        if not _shipping_module(table, module):
            return []
        found = path_sites(text, head if side == "head" else old, table)
        return None if found is None else [(s.line, s.literal) for s in _gated(module, found, rows)]

    return gated_of


def check_repo_paths(root: Path, base: str | None, failed: list[str]) -> int:
    """Add the third counter's findings; return the shipping modules scanned (the diff's and the package's)."""
    try:
        loaded = _load(root)
    except LOAD_ERRORS as exc:
        failed.append(f"repository paths: {exc}")
        return 0
    if loaded is None:
        return 0
    _table, rows, head = loaded
    _row_shape_findings(rows, head, failed)
    scanned = _package_findings(root, head, rows, failed)
    _stale_findings(root, head, rows, failed)
    if base is not None:
        scanned += _ratchet(root, base, head, rows, failed)
    return scanned


def _all_sites(root: Path) -> list[tuple[str, Site, bool]]:
    loaded = _load(root)
    if loaded is None:
        return []
    table, rows, index = loaded
    out: list[tuple[str, Site, bool]] = []
    for module in _modules(root, index):
        for site in path_sites(_read(root, module), index, table) or []:
            out.append((module, site, excused(module, site, rows)))
    return out


def census(root: Path) -> dict[tuple[str, str], int]:
    """Sites by (form, bucket) over every shipping module."""
    return dict(sorted(Counter((s.form, s.bucket) for _m, s, _e in _all_sites(root)).items()))


def census_lines(root: Path) -> list[str]:
    try:
        sites = _all_sites(root)
    except LOAD_ERRORS as exc:
        return [f"repository paths: unavailable: {exc}"]
    counts = Counter((s.form, s.bucket) for _m, s, _e in sites)
    lines = [f"repository paths {form} {bucket}: {n}" for (form, bucket), n in sorted(counts.items())]
    gated = sum(1 for _m, s, ex in sites if s.gated and not ex)
    free = sum(1 for _m, s, ex in sites if s.gated and ex)
    return [*lines, f"repository paths gated={gated} excused={free}"]
