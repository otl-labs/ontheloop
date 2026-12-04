"""Rules for docs/contracts/path-roles.yaml (rec-5908), run by validate_project_configuration.

Binds this repository only (Decision 211 cl.2): the existence and classification rules read this repository's layout and
release-classification.yaml; scripts/paths/roles.py holds the parse rules that ship. One finding per defect; the table is
read fresh on every call through parse_roles, so the body, roots and roles come from the one parser.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from scripts.checks.contracts import release_table
from scripts.paths import ProjectRootNotFound, resolve
from scripts.paths.roles import ROLES_REL, PathRoleError, Role, RoleTable, parse_roles

_ENVELOPE = frozenset({"contract", "amendment_log"})
_BODY_KEYS = frozenset({"semantics", "roots", "roles"})
_ROW_FIELDS = frozenset({"root", "path", "required"})
_PROJECT_BUCKETS = frozenset({"repository_only", "init_scaffold"})
_LABEL = "path-roles"
_TABLE = "path-roles.yaml"


def _structure(table: RoleTable) -> list[str]:
    out: list[str] = []
    for key in table.body:
        if key not in _ENVELOPE | _BODY_KEYS:
            out.append(f"{_LABEL}: unexpected top-level key {key!r} in {_TABLE}")
    names = list(table.roles)
    if names != sorted(names):
        out.append(f"{_LABEL}: roles are not sorted by name")
    semantics = table.body.get("semantics")
    if not isinstance(semantics, dict):
        return [*out, f"{_LABEL}: semantics must be a mapping"]
    wanted = _BODY_KEYS | _ROW_FIELDS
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
            out.append(f"{_LABEL}: role {role.name} path {rel} is unclassified in release-classification.yaml")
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
    path = root / ROLES_REL
    try:
        table = parse_roles(path.read_text(encoding="utf-8"), str(path))
    except (OSError, PathRoleError) as exc:
        return [f"{_LABEL}: {exc}"]
    findings = _structure(table)
    try:
        paths = resolve(root, release_root=root)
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
