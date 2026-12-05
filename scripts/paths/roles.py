"""The resolver's role list (rec-5908; release-boundary audit RB-01's role-keyed accessors).

Shipping code names repository content by role (role("plans")) instead of quoting a repository path. A role is a
root (which resolver root it sits under) and a default relative path, declared in docs/contracts/path-roles.yaml and
read only here. An adopter's override of a role path is a settings row (rec-5581), never an edit to the table.
Nothing here raises at import; role() fails loudly on an unknown name. Stdlib, PyYAML and scripts.paths.roots only: this
package moves into ontheloop unchanged (Decision 292 cl.5).

Move-time change: in a wheel the table is package data read through importlib.resources (Decision 292 cl.7), and a
release role becomes an importlib.resources read too, never release_root / path (no release role is seeded today).
"""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath
from types import MappingProxyType
from typing import Any

import yaml

from scripts.paths.roots import CONTRACTS_REL, ProjectPaths, current

ROLES_REL = PurePosixPath(CONTRACTS_REL, "path-roles.yaml").as_posix()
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


def parse_roles(text: str, label: str) -> RoleTable:
    try:
        body = yaml.load(text, Loader=_LOADER)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise PathRoleError(f"{label}: {exc}") from exc
    if not isinstance(body, dict):
        raise PathRoleError(f"{label}: not a YAML mapping")
    for key in ("roots", "roles"):
        if key not in body:
            raise PathRoleError(f"{label}: missing key {key}")
    roots = _roots(label, body["roots"])
    if not isinstance(body["roles"], dict):
        raise PathRoleError(f"{label}: roles must be a mapping")
    roles = {name: _row(label, name, row, roots) for name, row in body["roles"].items()}
    seen: dict[tuple[str, str], str] = {}
    for found in roles.values():
        target = (roots[found.root], found.path.rstrip("/").casefold())
        if target in seen:
            raise PathRoleError(f"{label}: roles {seen[target]} and {found.name} name one target ({found.root} {found.path})")
        seen[target] = found.name
    return RoleTable(MappingProxyType(body), MappingProxyType(roots), MappingProxyType(roles))


@functools.cache
def load_roles(release_root: Path) -> RoleTable:
    path = release_root / ROLES_REL
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PathRoleError(f"cannot read the role table {path}: {exc}") from exc
    return parse_roles(text, str(path))


def reset_cache() -> None:
    load_roles.cache_clear()


def _lookup(name: str, active: ProjectPaths) -> tuple[RoleTable, Role]:
    table = load_roles(active.release_root)
    found = table.roles.get(name)
    if found is None:
        raise UnknownRole(
            f"unknown role {name!r} in {active.release_root / ROLES_REL}; known roles: {', '.join(sorted(table.roles))}"
        )
    return table, found


def role(name: str, paths: ProjectPaths | None = None) -> Path:
    active = paths if paths is not None else current()
    table, found = _lookup(name, active)
    return getattr(active, _ROOT_ATTR[table.roots[found.root]]) / found.path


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
    return load_roles(active.release_root).roles
