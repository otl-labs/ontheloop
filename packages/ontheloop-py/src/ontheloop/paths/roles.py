"""The resolver's role list (rec-5908; release-boundary audit RB-01's role-keyed accessors).

Shipping code names repository content by role (role("plans")) instead of quoting a repository path. A role is a
root (which resolver root it sits under) and a default relative path. roles.yaml beside this module holds the roles
shipping code asks for, as package data; a project's own roles, which only its own code asks for, sit in its optional
table at PROJECT_ROLES under the instance root. That table adds names and never redefines a shipped one: an override of a
shipped role's path is a settings row (rec-5581).
Nothing here raises at import; role() fails loudly on an unknown name. Stdlib, PyYAML and ontheloop.paths.roots only.

A release role is read from a checkout only, until its file is package data too (Decision 292 cl.7).
"""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

import yaml

from ontheloop.paths.roots import TABLES_REL, ProjectPaths, _lazy_attr, current, files, release_root, table_source

CONTRACTS_REL: str  # served by _lazy_attr, for importers that take it from this module

if not TYPE_CHECKING:
    __getattr__ = _lazy_attr

ROLES_REL = PurePosixPath(TABLES_REL, "roles.yaml").as_posix()
# Where a ref from before the resolver's move into the package keeps the shipped table (rec-7811).
FORMER_TABLE = "scripts/paths/roles.yaml"
PROJECT_ROLES = "paths/roles.yaml"
_ROOT_ATTR = {
    "release_root": "release_root",
    "project_root": "project_root",
    "instance_root": "instance_root",
    "runtime_root": "runtime_root",
}
DIRECTORY_ROOTS = frozenset({"release_root", "project_root", "instance_root", "runtime_root"})
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_ROW_FIELDS = frozenset({"root", "path", "required"})


class PathRoleError(ValueError):
    """The role table is malformed or unreadable; the message names the label and the offending key."""


class UnknownRole(PathRoleError):
    """role() was asked for a name the table does not hold."""


@dataclass(frozen=True)
class Role:
    name: str
    root: str
    path: str
    required: bool


@dataclass(frozen=True)
class RoleTable:
    body: Mapping[str, Any]
    roots: Mapping[str, str]
    roles: Mapping[str, Role]


def _loader() -> type[yaml.SafeLoader]:
    class Loader(yaml.SafeLoader):
        pass

    def construct(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _value in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.YAMLError(f"duplicate key {key!r}")
            seen.add(key)
        return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)

    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct)
    return Loader


_LOADER = _loader()


def bad_path(path: Any) -> str | None:
    if not isinstance(path, str) or not path:
        return "must be a non-empty string"
    if path.startswith("/") or "\\" in path:
        return "must be relative with forward slashes"
    if ":" in path.split("/")[0]:
        return "has a drive letter or colon in its first segment"
    segments = path[:-1].split("/") if path.endswith("/") else path.split("/")
    if any(s in ("", ".", "..") for s in segments):
        return "has an empty, . or .. segment"
    return None


def _roots(label: str, value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise PathRoleError(f"{label}: roots must be a mapping")
    for key, field in value.items():
        if not isinstance(key, str):
            raise PathRoleError(f"{label}: roots key {key!r} must be a string")
        if field not in DIRECTORY_ROOTS:
            raise PathRoleError(f"{label}: roots.{key} must be one of {sorted(DIRECTORY_ROOTS)}, got {field!r}")
    return dict(value)


def _row(label: str, name: Any, row: Any, roots: Mapping[str, str]) -> Role:
    if not isinstance(name, str) or not _NAME.match(name):
        raise PathRoleError(f"{label}: role name {name!r} must be a string matching {_NAME.pattern}")
    if not isinstance(row, dict):
        raise PathRoleError(f"{label}: roles.{name} must be a mapping")
    if set(row) != _ROW_FIELDS:
        raise PathRoleError(f"{label}: roles.{name} must have exactly the fields {sorted(_ROW_FIELDS)}")
    if not isinstance(row["root"], str):
        raise PathRoleError(f"{label}: roles.{name}.root must be a string")
    if row["root"] not in roots:
        raise PathRoleError(f"{label}: roles.{name}.root {row['root']!r} is not a key of roots")
    if not isinstance(row["required"], bool):
        raise PathRoleError(f"{label}: roles.{name}.required must be a bool")
    if problem := bad_path(row["path"]):
        raise PathRoleError(f"{label}: roles.{name}.path {problem}")
    return Role(name, row["root"], row["path"], row["required"])


def _body(text: str, label: str, keys: tuple[str, ...]) -> dict[Any, Any]:
    try:
        body = yaml.load(text, Loader=_LOADER)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise PathRoleError(f"{label}: {exc}") from exc
    if not isinstance(body, dict):
        raise PathRoleError(f"{label}: not a YAML mapping")
    for key in keys:
        if key not in body:
            raise PathRoleError(f"{label}: missing key {key}")
    if not isinstance(body["roles"], dict):
        raise PathRoleError(f"{label}: roles must be a mapping")
    return body


def _refuse_shared_target(label: str, roots: Mapping[str, str], roles: Mapping[str, Role]) -> None:
    seen: dict[tuple[str, str], str] = {}
    for found in roles.values():
        target = (roots[found.root], found.path.rstrip("/").casefold())
        if target in seen:
            raise PathRoleError(f"{label}: roles {seen[target]} and {found.name} name one target ({found.root} {found.path})")
        seen[target] = found.name


def parse_roles(text: str, label: str) -> RoleTable:
    body = _body(text, label, ("roots", "roles"))
    roots = _roots(label, body["roots"])
    roles = {name: _row(label, name, row, roots) for name, row in body["roles"].items()}
    _refuse_shared_target(label, roots, roles)
    return RoleTable(MappingProxyType(body), MappingProxyType(roots), MappingProxyType(roles))


def parse_project_roles(text: str, label: str, shipped: RoleTable) -> RoleTable:
    """The shipped table plus a project's own rows, written on the shipped table's root names, release_root excepted."""
    body = _body(text, label, ("roles",))
    if extra := sorted(map(str, set(body) - {"roles"})):
        raise PathRoleError(f"{label}: a project role table holds only roles, not {', '.join(extra)}")
    if again := sorted(set(body["roles"]) & set(shipped.roles)):
        raise PathRoleError(f"{label}: redefines the shipped roles {', '.join(again)}; override a role path in the settings")
    roots = {name: field for name, field in shipped.roots.items() if field != "release_root"}
    own = {name: _row(label, name, row, roots) for name, row in body["roles"].items()}
    roles = {**shipped.roles, **own}
    _refuse_shared_target(label, shipped.roots, roles)
    return RoleTable(shipped.body, shipped.roots, MappingProxyType(roles))


@functools.cache
def shipped_roles(tables: Path | None = None) -> RoleTable:
    source = table_source("roles.yaml", tables)
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise PathRoleError(f"cannot read the role table {source}: {exc}") from exc
    return parse_roles(text, str(source))


@functools.cache
def load_roles(tables: Path | None, instance_root: Path) -> RoleTable:
    """The shipped roles and the project's own, in one table."""
    shipped = shipped_roles(tables)
    path = instance_root / PROJECT_ROLES
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return shipped
    except OSError as exc:
        raise PathRoleError(f"cannot read the project role table {path}: {exc}") from exc
    return parse_project_roles(text, str(path), shipped)


def project_roles_rel(instance_rel: str) -> str:
    """The project role table's path relative to the project root, for git arguments and tree checks."""
    return PurePosixPath(instance_rel, PROJECT_ROLES).as_posix()


def reset_cache() -> None:
    files.cache_clear()
    shipped_roles.cache_clear()
    load_roles.cache_clear()


def _lookup(name: str, active: ProjectPaths) -> tuple[RoleTable, Role]:
    table = load_roles(active.tables, active.instance_root)
    found = table.roles.get(name)
    if found is None:
        raise UnknownRole(
            f"unknown role {name!r} in {table_source('roles.yaml', active.tables)} and "
            f"{active.instance_root / PROJECT_ROLES}; known roles: {', '.join(sorted(table.roles))}"
        )
    return table, found


def shipped_from(read: Callable[[str], str | None]) -> tuple[str, str | None]:
    """(path, text) of the shipped table at a ref, whichever side of its move the ref is on; (ROLES_REL, None) without one."""
    return next(((rel, text) for rel in (ROLES_REL, FORMER_TABLE) if (text := read(rel)) is not None), (ROLES_REL, None))


def table_rels(instance_rel: str) -> tuple[str, ...]:
    """Every path table_from may read, for a caller that fetches a ref's files in one batch."""
    return (ROLES_REL, FORMER_TABLE, project_roles_rel(instance_rel))


def table_from(read: Callable[[str], str | None], instance_rel: str, label: str) -> RoleTable | None:
    """One tree's role table through read(project-relative path) -> text or None; None when it holds no table.

    The shipped table, from whichever side of the resolver's move the tree is on, merged with the project's own.
    """
    shipped_rel, text = shipped_from(read)
    if text is None:
        return None
    shipped = parse_roles(text, f"{label}:{shipped_rel}")
    own_rel = project_roles_rel(instance_rel)
    own = read(own_rel)
    return parse_project_roles(own, f"{label}:{own_rel}", shipped) if own is not None else shipped


def role(name: str, paths: ProjectPaths | None = None) -> Path:
    active = paths if paths is not None else current()
    table, found = _lookup(name, active)
    root = table.roots[found.root]
    return (release_root(active) if root == "release_root" else getattr(active, _ROOT_ATTR[root])) / found.path


def role_rel(name: str, paths: ProjectPaths | None = None) -> str:
    """A role's location relative to the project root, forward slashes, a directory role keeping its trailing /.

    For git arguments and comparisons with git output, with git run at cwd = the project root (SA-19); never for
    filesystem reads (role() serves those). Runs no subprocess. A runtime or release role has no such location.
    """
    active = paths if paths is not None else current()
    table, found = _lookup(name, active)
    root = table.roots[found.root]
    if root == "project_root":
        prefix: tuple[str, ...] = ()
    elif root == "instance_root":
        project = PurePath(os.path.normpath(active.project_root))
        instance = PurePath(os.path.normpath(active.instance_root))
        try:
            prefix = instance.relative_to(project).parts
        except ValueError:
            raise PathRoleError(
                f"role {name!r} sits under {root}, which is not under the project root {project}; no project-relative path"
            ) from None
    else:
        reason = (
            "a runtime role has no tree path" if root == "runtime_root" else "a release role is not under the project root"
        )
        raise PathRoleError(f"role {name!r} sits under {root}: {reason}")
    rel = PurePosixPath(*prefix, found.path).as_posix()
    return rel + "/" if found.path.endswith("/") else rel


def role_table(paths: ProjectPaths | None = None) -> Mapping[str, Role]:
    active = paths if paths is not None else current()
    return load_roles(active.tables, active.instance_root).roles
# timing trial, never merged
