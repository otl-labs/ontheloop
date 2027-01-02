"""Which path role table a row belongs in, a leg of validate_file_location_roots (rec-6813; Decision 301 cl.1).

The package's paths/roles.yaml ships, so it holds a role shipping code asks for and nothing else; the project's own table holds
the rest. A shipping module (scripts/checks/hygiene/_repo_paths.py) asks for a role by a literal name in role() or
role_rel() (positional or name=), role_table()[...] or role_table().get(...), under the imported name or an alias.
(a) A name so asked for and declared only in the project table fails: an adopter, who has no such table, would get
UnknownRole. (b) A shipped row other than a release role fails when no shipping module that uses the accessors holds its
name as a string. (b) reads any string so that a name passed through a variable counts as a use; (a) misses that spelling,
which the project table's reader sees only when an adopter's tree runs it.
A check manifest and scripts/checks/_schema.py ask for a role with a role: pattern in pre_globs (rec-6234), which counts
in (a) and (b). (c) A plain pattern there that is a file role's path, or lies under a directory role's, fails: the
pattern names the role, so that moving the file edits one row. Not in (c): a role only the project table holds, in a
manifest that ships, because (a) forbids the name there; and a runtime or release role, which has no path in the project tree.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

import yaml

from ontheloop.paths.at_ref import rel_in_table, tree_reader
from ontheloop.paths.roles import ROLES_REL, RoleTable, parse_project_roles, parse_roles, project_roles_rel
from ontheloop.paths.roots import TABLES_REL
from scripts.checks import _manifest_globs
from scripts.checks.contracts import release_table
from scripts.checks.contracts._path_roles import instance_rel
from scripts.checks.hygiene import _moved_imports, _repo_paths
from scripts.checks.registry import ROLE_PREFIX, role_name

_LABEL = "role homes"
_CALLS = frozenset({"role", "role_rel"})
_ACCESSORS = _CALLS | {"role_table"}
_RESOLVER = f"{TABLES_REL}/"
_RESOLVER_NAMES = _moved_imports.names("ontheloop.paths")
_SCHEMA = "scripts/checks/_schema.py"
_MANIFEST = re.compile(r"scripts/checks/[^/]+/_manifest\.py")


def _name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _imports_resolver(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if node.level:
            return module.split(".")[0] == "paths" or (not module and any(a.name == "paths" for a in node.names))
        return any(f"{module}.{a.name}".startswith(_RESOLVER_NAMES) for a in node.names)
    return isinstance(node, ast.Import) and any(a.name.startswith(_RESOLVER_NAMES) for a in node.names)


def asked(text: str) -> tuple[set[str], set[str]]:
    """(names asked for by a literal, every string held by a module that uses the accessors)."""
    if "paths" not in text:
        return set(), set()
    nodes = list(ast.walk(ast.parse(text)))
    aliases = {
        a.asname: a.name for n in nodes if isinstance(n, ast.ImportFrom) and _imports_resolver(n) for a in n.names if a.asname
    }

    def called(node: ast.AST) -> str:
        return aliases.get(_name(node), _name(node))

    if not any(_imports_resolver(node) for node in nodes) or not any(called(node) in _ACCESSORS for node in nodes):
        return set(), set()
    held = {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    literal: set[str] = set()
    for node in nodes:
        found: ast.AST | None = None
        if isinstance(node, ast.Call) and called(node.func) in _CALLS:
            found = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "name"), None)
        elif isinstance(node, ast.Call) and _name(node.func) == "get" and node.args:
            table = node.func.value if isinstance(node.func, ast.Attribute) else None
            if isinstance(table, ast.Call) and called(table.func) == "role_table":
                found = node.args[0]
        elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Call) and called(node.value.func) == "role_table":
            found = node.slice
        if isinstance(found, ast.Constant) and isinstance(found.value, str):
            literal.add(found.value)
    return literal, held


def patterns(rel: str, text: str) -> set[str]:
    """Every pre_globs string a check manifest writes, or every string of _schema.py's shared tuples; nothing elsewhere."""
    if rel == _SCHEMA:
        return {glob for globs in _manifest_globs.schema_glob_tuples(text).values() for glob in globs}
    if not _MANIFEST.fullmatch(rel):
        return set()
    values = [n.value for n in ast.walk(ast.parse(text)) if isinstance(n, ast.keyword) and n.arg == "pre_globs"]
    return {n.value for v in values for n in ast.walk(v) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def _rels(table: RoleTable, names: Iterable[str], instance: str) -> dict[str, str]:
    return {rel: name for name in names if (rel := rel_in_table(table, name, instance)) is not None}


def role_form(glob: str, rels: Mapping[str, str]) -> str | None:
    """The role: spelling of a plain pattern that copies a role's path (rels maps a path to its role), else None."""
    if glob in rels:
        return f"{ROLE_PREFIX}{rels[glob]}" + ("/**" if glob.endswith("/") else "")
    above = max((rel for rel in rels if rel.endswith("/") and glob.startswith(rel) and glob != rel), key=len, default=None)
    return f"{ROLE_PREFIX}{rels[above]}/{glob.removeprefix(above)}" if above else None


def check_role_homes(root: Path, failed: list[str]) -> None:
    """Add a finding per row in the wrong table; silent in a tree without a shipped role table."""
    own_rel = project_roles_rel(instance_rel())
    read = tree_reader(root)
    try:
        text, own = read(ROLES_REL), read(own_rel)
        if text is None:
            return
        shipped = parse_roles(text, ROLES_REL)
        table = parse_project_roles(own, own_rel, shipped) if own is not None else shipped
        release = release_table.load(root / release_table.CONTRACT_REL)
        tracked = release_table.tracked_paths(root)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        failed.append(f"{_LABEL}: cannot read the tables: {exc}")
        return
    own_names = set(table.roles) - set(shipped.roles)
    all_rels = _rels(table, table.roles, instance_rel())
    shipped_rels = _rels(table, shipped.roles, instance_rel())
    askers: dict[str, str] = {}
    held: set[str] = set()
    for rel in tracked:
        ships = _repo_paths._shipping_module(release, rel)
        manifest = rel == _SCHEMA or _MANIFEST.fullmatch(rel) is not None
        if rel.startswith(_RESOLVER) or not (ships or manifest) or not (root / rel).is_file():
            continue
        try:
            text = _repo_paths._read(root, rel)
            globs = patterns(rel, text)
            literal, strings = asked(text)
        except (SyntaxError, ValueError, RecursionError):
            continue
        for glob in sorted(globs):
            if form := role_form(glob, shipped_rels if ships else all_rels):
                failed.append(f"{_LABEL}: {rel} copies a role's path in pre_globs: write {form!r}, not {glob!r}")
        if not ships:
            continue
        named = {name for glob in globs if (name := role_name(glob))}
        literal, strings = literal | named, strings | named
        held |= strings
        for name in literal & own_names:
            askers.setdefault(name, rel)
    for name, rel in sorted(askers.items()):
        failed.append(f"{_LABEL}: {rel} ships and asks for {name}, which only {own_rel} declares; move its row to {ROLES_REL}")
    for found in shipped.roles.values():
        if shipped.roots[found.root] != "release_root" and found.name not in held:
            failed.append(f"{_LABEL}: no shipping module names {found.name}; move its row from {ROLES_REL} to {own_rel}")
# timing trial, never merged
