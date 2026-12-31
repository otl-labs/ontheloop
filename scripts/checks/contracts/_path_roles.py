"""Rules for the path role tables (rec-5908), run by validate_project_configuration.

The shipped table is the package's paths/roles.yaml; this repository's own roles are in the project table under
the instance root; docs/contracts/path-roles.yaml holds their field semantics and names both files.

Binds this repository only (Decision 211 cl.2): the existence and classification rules read this repository's layout and
release-classification.yaml; ontheloop.paths.roles holds the parse rules that ship. One finding per defect; the table is
read fresh on every call through the resolver's own parsers, so the body, roots and roles come from them.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import yaml

from ontheloop.paths import ProjectRootNotFound, contract_rel, resolve
from ontheloop.paths.at_ref import tree_reader
from ontheloop.paths.roles import (
    ROLES_REL,
    PathRoleError,
    Role,
    RoleTable,
    parse_project_roles,
    parse_roles,
    project_roles_rel,
)
from ontheloop.paths.roots import TABLES_REL, files
from scripts.checks.contracts import release_table

_ENVELOPE = frozenset({"contract", "amendment_log"})
_CONTRACT_KEYS = frozenset({"semantics", "tables"})
_TABLE_KEYS = frozenset({"roots", "roles"})
_ROW_FIELDS = frozenset({"root", "path", "required"})
_PROJECT_BUCKETS = frozenset({"repository_only", "init_scaffold"})
_LABEL = "path-roles"
_TABLE = "path-roles.yaml"


def instance_rel() -> str:
    return PurePosixPath(files().project_file).parent.as_posix()


def _structure(shipped: RoleTable, own_names: list[str]) -> list[str]:
    out = [f"{_LABEL}: unexpected top-level key {key!r} in {ROLES_REL}" for key in shipped.body if key not in _TABLE_KEYS]
    for rel, names in ((ROLES_REL, list(shipped.roles)), (project_roles_rel(instance_rel()), own_names)):
        if names != sorted(names):
            out.append(f"{_LABEL}: roles are not sorted by name in {rel}")
    return out


def _contract(root: Path) -> list[str]:
    try:
        body = yaml.safe_load((root / contract_rel(_TABLE)).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return [f"{_LABEL}: cannot read {_TABLE}: {exc}"]
    if not isinstance(body, dict):
        return [f"{_LABEL}: {_TABLE} is not a mapping"]
    out = [f"{_LABEL}: unexpected top-level key {key!r} in {_TABLE}" for key in body if key not in _ENVELOPE | _CONTRACT_KEYS]
    homes = {"shipped": ROLES_REL, "project": project_roles_rel(instance_rel())}
    if body.get("tables") != homes:
        out.append(f"{_LABEL}: {_TABLE} tables must be {homes}, where the resolver reads the tables")
    semantics = body.get("semantics")
    if not isinstance(semantics, dict):
        return [*out, f"{_LABEL}: semantics must be a mapping"]
    wanted = _CONTRACT_KEYS | _TABLE_KEYS | _ROW_FIELDS
    for key in sorted(map(str, set(semantics) - wanted)):
        out.append(f"{_LABEL}: semantics key {key!r} names no body key or row field")
    for key in sorted(wanted - set(semantics)):
        out.append(f"{_LABEL}: {key!r} has no semantics entry")
    return out


def _bucket_ok(role: Role, row: release_table.Row, table: RoleTable) -> bool:
    kind = table.roots[role.root]
    if kind == "release_root":
        return row.kind == "bucket" and row.bucket == "release_schema_defaults"
    return row.kind == "split" or (row.kind == "bucket" and row.bucket in _PROJECT_BUCKETS)


def _repo_rel(role: Role, table: RoleTable, base_rel: dict[str, str]) -> str:
    prefix = base_rel[table.roots[role.root]]
    return f"{prefix}/{role.path}" if prefix else role.path


def _classification(table: RoleTable, root: Path, base_rel: dict[str, str], local_rel: str) -> list[str]:
    try:
        rows = release_table.load(root / release_table.CONTRACT_REL)
    except (OSError, ValueError) as exc:
        return [f"{_LABEL}: cannot read release classification: {exc}"]
    out: list[str] = []
    for role in table.roles.values():
        field = table.roots[role.root]
        if field == "runtime_root":
            continue
        rel = _repo_rel(role, table, base_rel)
        if field != "release_root" and (rel == local_rel or rel.startswith(local_rel + "/")):
            out.append(f"{_LABEL}: role {role.name} ({rel}) is under per-clone state; only a runtime role names it")
            continue
        own = rows.resolve(rel)
        if own is None:
            out.append(f"{_LABEL}: role {role.name} path {rel} is unclassified in {release_table.ROWS_REL}")
            continue
        candidates = [(rel, own)]
        if role.path.endswith("/"):
            under = [(k, v) for k, v in {**rows.directories, **rows.files}.items() if k.startswith(rel) and k != rel]
            candidates += sorted(under)
        for path, row in candidates:
            if not _bucket_ok(role, row, table):
                out.append(f"{_LABEL}: role {role.name} ({field}) over {release_table.describe(path, row)}")
                break
    return out


def _duplicates(table: RoleTable, base_rel: dict[str, str]) -> list[str]:
    seen: dict[str, Role] = {}
    out: list[str] = []
    for role in table.roles.values():
        if table.roots[role.root] == "release_root":
            continue
        rel = _repo_rel(role, table, base_rel).rstrip("/").casefold()
        if rel in seen:
            out.append(f"{_LABEL}: roles {seen[rel].name} and {role.name} name one target ({rel})")
        else:
            seen[rel] = role
    return out


def _existence(table: RoleTable, paths: object) -> list[str]:
    out: list[str] = []
    for role in table.roles.values():
        field = table.roots[role.root]
        if not role.required or field == "runtime_root":
            continue
        target = getattr(paths, field) / role.path
        ok = target.is_dir() if role.path.endswith("/") else target.is_file()
        if not ok:
            out.append(f"{_LABEL}: required role {role.name} path {role.path} is missing under {field}")
    return out


def _rel(path: Path, base: Path) -> str:
    rel = PurePosixPath(path.relative_to(base)).as_posix()
    return "" if rel == "." else rel


def check_path_roles(root: Path) -> list[str]:
    own_rel = project_roles_rel(instance_rel())
    try:
        read = tree_reader(root)
        text, own = read(ROLES_REL), read(own_rel)
        if text is None:
            return [f"{_LABEL}: {ROLES_REL} is missing"]
        shipped = parse_roles(text, ROLES_REL)
        table = parse_project_roles(own, own_rel, shipped) if own is not None else shipped
    except (OSError, PathRoleError) as exc:
        return [f"{_LABEL}: {exc}"]
    findings = [*_contract(root), *_structure(shipped, [n for n in table.roles if n not in shipped.roles])]
    try:
        paths = resolve(root, release_root=root, tables=root / TABLES_REL)
    except ProjectRootNotFound as exc:
        return [*findings, f"{_LABEL}: {exc}"]
    base_rel = {
        "release_root": "",
        "project_root": "",
        "instance_root": _rel(paths.instance_root, paths.project_root),
        "runtime_root": _rel(paths.runtime_root, paths.project_root),
    }
    local_rel = base_rel["runtime_root"]
    return [
        *findings,
        *_existence(table, paths),
        *_duplicates(table, base_rel),
        *_classification(table, root, base_rel, local_rel),
    ]
