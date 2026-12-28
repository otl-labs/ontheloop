"""Which path role table a row belongs in, a leg of validate_file_location_roots (rec-6813; Decision 301 cl.1).

scripts/paths/roles.yaml ships, so it holds a role shipping code asks for and nothing else; the project's own table holds
the rest. A shipping module (scripts/checks/hygiene/_repo_paths.py) asks for a role by a literal name in role() or
role_rel() (positional or name=), role_table()[...] or role_table().get(...), under the imported name or an alias.
(a) A name so asked for and declared only in the project table fails: an adopter, who has no such table, would get
UnknownRole. (b) A shipped row other than a release role fails when no shipping module that uses the accessors holds its
name as a string. (b) reads any string so that a name passed through a variable counts as a use; (a) misses that spelling,
which the project table's reader sees only when an adopter's tree runs it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import yaml

from scripts.checks.contracts import release_table
from scripts.checks.contracts._path_roles import instance_rel
from scripts.checks.hygiene import _repo_paths
from scripts.paths.at_ref import tree_reader
from scripts.paths.roles import ROLES_REL, parse_project_roles, parse_roles, project_roles_rel

_LABEL = "role homes"
_CALLS = frozenset({"role", "role_rel"})
_ACCESSORS = _CALLS | {"role_table"}
_RESOLVER = "scripts/paths/"


def _name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _imports_resolver(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if node.level:
            return module.split(".")[0] == "paths" or (not module and any(a.name == "paths" for a in node.names))
        return module.startswith("scripts.paths") or (module == "scripts" and any(a.name == "paths" for a in node.names))
    return isinstance(node, ast.Import) and any(a.name.startswith("scripts.paths") for a in node.names)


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
    askers: dict[str, str] = {}
    held: set[str] = set()
    for rel in tracked:
        if rel.startswith(_RESOLVER) or not _repo_paths._shipping_module(release, rel) or not (root / rel).is_file():
            continue
        try:
            literal, strings = asked(_repo_paths._read(root, rel))
        except (SyntaxError, ValueError, RecursionError):
            continue
        held |= strings
        for name in literal & own_names:
            askers.setdefault(name, rel)
    for name, rel in sorted(askers.items()):
        failed.append(f"{_LABEL}: {rel} ships and asks for {name}, which only {own_rel} declares; move its row to {ROLES_REL}")
    for found in shipped.roles.values():
        if shipped.roots[found.root] != "release_root" and found.name not in held:
            failed.append(f"{_LABEL}: no shipping module names {found.name}; move its row from {ROLES_REL} to {own_rel}")
