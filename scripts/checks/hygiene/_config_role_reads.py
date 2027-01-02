"""Literal reads of roled config files, the fourth counter of validate_file_location_roots (rec-6110; Decision 301 cl.5).

A roled target is a row of the path role tables at head (the package's paths/roles.yaml and the project's own,
ontheloop/paths/roles.yaml) that is a project role under config/, or an instance or release role (the tracked homes
T4.40 moves config files to), at its repository-relative path; a directory row covers every path under it. Over the
diff's changed .py pairs under _repo_paths.TREES (Lambda-packaged files left out), each module's count on both sides,
both under head's role table, is (a) path and glob literals naming a roled target or a path under one and (b)
folder-role joins: role() or role_rel() with a known literal name joined to string literals that land on a target
holding its own role. A module whose head count exceeds its base count fails. Shrink-only against the base (the
_zero_lock pattern, Decision 187 cl.1): no roster, no exemption list.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from ontheloop.paths import ProjectRootNotFound, resolve
from ontheloop.paths.at_ref import table_from, tree_reader
from ontheloop.paths.roles import ROLES_REL, PathRoleError, RoleTable
from scripts.checks.contracts import _path_roles, release_table
from scripts.checks.hygiene import _repo_paths

_LABEL = "config role reads"
_COUNTED = ("project_root", "instance_root", "release_root")
_ROLE_CALLS = frozenset({"role", "role_rel"})
REMEDY = (
    "read it through ontheloop.paths.role or role_rel (the per-file role, not a folder role joined to its file name); a "
    "stdlib-only runner takes the path as an argument from its caller instead"
)


@dataclass(frozen=True)
class Roles:
    targets: frozenset[str]
    directories: frozenset[str]
    rels: dict[str, str]
    owned: frozenset[str]


@dataclass(frozen=True)
class Loaded:
    roles: Roles
    head: _repo_paths.Index


def _rel_base(root: Path, table: RoleTable) -> dict[str, str]:
    base = {"release_root": "", "project_root": "", "instance_root": "", "runtime_root": ""}
    if any(table.roots[r.root] == "instance_root" for r in table.roles.values()):
        paths = resolve(root)
        base["instance_root"] = _path_roles._rel(paths.instance_root, paths.project_root)
    return base


def _roles(root: Path, table: RoleTable) -> Roles:
    base = _rel_base(root, table)
    targets: set[str] = set()
    directories: set[str] = set()
    rels: dict[str, str] = {}
    for found in table.roles.values():
        field = table.roots[found.root]
        if field == "runtime_root":
            continue
        rel = _path_roles._repo_rel(found, table, base).rstrip("/")
        rels[found.name] = rel
        if field in _COUNTED and (field != "project_root" or rel.startswith("config/")):
            targets.add(rel)
            if found.path.endswith("/"):
                directories.add(rel)
    return Roles(frozenset(targets), frozenset(directories), rels, frozenset(rels.values()))


def _base_has(root: Path, base: str, rel: str) -> bool:
    return _repo_paths._git(root, "cat-file", "-e", f"{base}:{rel}").returncode == 0


def _load(root: Path, base: str | None) -> Loaded | str | None:
    """The head tables, a failure reason, or None when there is no role surface at head or at the base."""
    if not (root / ROLES_REL).is_file():
        if base is not None and _base_has(root, base, ROLES_REL):
            return f"{ROLES_REL} is present at {base} but absent at head"
        return None
    try:
        table = cast(RoleTable, table_from(tree_reader(root), _path_roles.instance_rel(), "head"))
    except (OSError, PathRoleError) as exc:
        return f"cannot read the role tables: {exc}"
    if not (root / release_table.CONTRACT_REL).is_file():
        return f"{release_table.CONTRACT_REL} is absent at head"
    try:
        release = release_table.load(root / release_table.CONTRACT_REL)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return f"cannot read {release_table.CONTRACT_REL}: {exc}"
    try:
        roles = _roles(root, table)
    except ProjectRootNotFound as exc:
        return f"the project root does not resolve for an instance role: {exc}"
    try:
        tracked = release_table.tracked_paths(root)
    except ValueError as exc:
        return f"git ls-files failed: {exc}"
    return Loaded(roles, _repo_paths.Index(tracked, release))


def _under(literal: str, roles: Roles) -> bool:
    return literal in roles.targets or any(literal.startswith(d + "/") for d in roles.directories)


def _role_call(node: ast.expr, roles: Roles) -> str | None:
    if not isinstance(node, ast.Call) or _repo_paths._call_name(node) not in _ROLE_CALLS or not node.args:
        return None
    first = node.args[0]
    if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
        return None
    return first.value if first.value in roles.rels else None


def _join_sites(tree: ast.AST, roles: Roles) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []

    def visit(node: ast.AST) -> None:
        if isinstance(node, (ast.Raise, ast.Assert, ast.JoinedStr)):
            return
        if isinstance(node, ast.Call) and _repo_paths._call_name(node) in _repo_paths._SINKS:
            for kw in node.keywords:
                visit(kw.value)
            return
        ops = _repo_paths._operands(node) if isinstance(node, (ast.BinOp, ast.Call)) else None  # type: ignore[arg-type]
        if ops is not None and len(ops) >= 2:
            for i, op in enumerate(ops):
                name = _role_call(op, roles)
                if name is None:
                    continue
                run: list[str] = []
                for nxt in ops[i + 1 :]:
                    if not _repo_paths._is_str(nxt):
                        break
                    run.append(nxt.value.strip("/"))  # type: ignore[attr-defined]
                joined = "/".join([roles.rels[name], *(p for p in run if p)])
                if run and joined != roles.rels[name] and joined in roles.owned:
                    out.append((getattr(node, "lineno", 0), joined))
            for op in ops:
                visit(op)
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return out


def module_sites(text: str, index: _repo_paths.Index, roles: Roles) -> list[tuple[int, str]] | None:
    """(line, literal) per counted site in one module's source; None when the text does not parse."""
    tree = _repo_paths.parse(text)
    if tree is None:
        return None
    found = _repo_paths.path_sites(text, index, index.table) or []
    sites = [(s.line, s.literal) for s in found if s.form in ("path", "glob") and _under(s.literal, roles)]
    return sorted(sites + _join_sites(tree, roles))


def _lambda_packaged() -> list[str]:
    from scripts.lambda_manifest import derive_lambda_file_patterns

    return derive_lambda_file_patterns()


def _packaged(rel: str, patterns: list[str]) -> bool:
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in patterns)


def _base_index(root: Path, base: str, loaded: Loaded, failed: list[str]) -> _repo_paths.Index | None:
    tree = _repo_paths._git(root, "ls-tree", "-r", "--name-only", "-z", base)
    if tree.returncode != 0:
        failed.append(f"{_LABEL}: git ls-tree {base} failed: {_repo_paths._text(tree.stderr).strip()}")
        return None
    return _repo_paths.Index((p for p in _repo_paths._text(tree.stdout).split("\0") if p), loaded.head.table)


def _base_sites(root: Path, base: str, old: str, index: _repo_paths.Index, roles: Roles) -> list[tuple[int, str]] | str:
    shown = _repo_paths._git(root, "show", f"{base}:{old}")
    if shown.returncode != 0:
        return f"{_LABEL}: git show {base}:{old} failed: {_repo_paths._text(shown.stderr).strip()}"
    return module_sites(_repo_paths._text(shown.stdout), index, roles) or []


def check_config_role_reads(root: Path, base: str, failed: list[str]) -> int:
    """Add the leg's findings; return the changed modules scanned at head."""
    loaded = _load(root, base)
    if loaded is None:
        return 0
    if isinstance(loaded, str):
        failed.append(f"{_LABEL}: {loaded}")
        return 0
    if not loaded.roles.targets:
        return 0
    scratch: list[str] = []
    pairs = _repo_paths._pairs(root, base, scratch)
    if pairs is None:
        failed.extend(f"{_LABEL}: {line}" for line in scratch)
        return 0
    old_index = _base_index(root, base, loaded, failed)
    if old_index is None:
        return 0
    patterns = _lambda_packaged()
    scanned = 0
    for old, new in pairs:
        head_sites: list[tuple[int, str]] = []
        if new is not None and (root / new).is_file() and not _packaged(new, patterns):
            parsed = module_sites(_repo_paths._read(root, new), loaded.head, loaded.roles)
            if parsed is None:
                failed.append(f"{_LABEL}: {new} does not parse; fix its syntax")
                continue
            head_sites = parsed
            scanned += 1
        base_sites: list[tuple[int, str]] = []
        if old is not None and not _packaged(old, patterns):
            got = _base_sites(root, base, old, old_index, loaded.roles)
            if isinstance(got, str):
                failed.append(got)
                continue
            base_sites = got
        if len(head_sites) > len(base_sites):
            shown = ", ".join(f"{n} {lit}" for n, lit in head_sites)
            failed.append(
                f"{_LABEL}: {new} reads roled config files by literal at {len(head_sites)} sites against "
                f"{len(base_sites)} at the base (lines {shown}); {REMEDY}"
            )
    return scanned


def census_count(root: Path) -> int | str:
    """Counted sites over every tracked module under TREES at head, or the load reason instead of a number."""
    loaded = _load(root, None)
    if loaded is None:
        return f"no role surface ({ROLES_REL} absent)"
    if isinstance(loaded, str):
        return loaded
    patterns = _lambda_packaged()
    total = 0
    for rel in sorted(loaded.head.files):
        if rel.endswith(".py") and any(rel.startswith(t + "/") for t in _repo_paths.TREES) and not _packaged(rel, patterns):
            if (root / rel).is_file():
                total += len(module_sites(_repo_paths._read(root, rel), loaded.head, loaded.roles) or [])
    return total
