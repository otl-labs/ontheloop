"""Where a role's path sat at another commit (rec-6113).

Pure, no subprocess: callers pass a reader of one commit's text. FORMER holds each moved role's path before its move and
FORMER_TABLE the role table's, the one home of an old path in code; a ref whose table is missing or unparseable falls
back to FORMER, then to head's path, so a tree without a role table (a fixture repository) still finds its files.
FORMER_TABLE goes once no ref a caller reads predates the change that moved the table (rec-6813): role_rel_at_ref's
callers pass a pull request's base.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from types import MappingProxyType

from scripts.paths.roles import (
    ROLES_REL,
    PathRoleError,
    RoleTable,
    parse_project_roles,
    parse_roles,
    project_roles_rel,
)
from scripts.paths.roots import CONTRACTS_REL

FORMER_TABLE = PurePosixPath(CONTRACTS_REL, "path-roles.yaml").as_posix()

FORMER: Mapping[str, str] = MappingProxyType(
    {
        "verification_registry": "config/agent/verification_registry/",
        "known_red": "config/agent/verification_registry/known_red.yaml",
    }
)


def tree_reader(root: Path) -> Callable[[str], str | None]:
    """A reader over a working tree, for table_from."""

    def read(rel: str) -> str | None:
        path = root / rel
        return path.read_text(encoding="utf-8") if path.is_file() else None

    return read


def table_from(read: Callable[[str], str | None], instance_rel: str, label: str) -> RoleTable | None:
    """One tree's role table through read(project-relative path) -> text or None; None when it holds no table.

    The shipped table merged with the project's own, or the one table a tree from before the split held.
    """
    text = read(ROLES_REL)
    if text is None:
        former = read(FORMER_TABLE)
        return parse_roles(former, f"{label}:{FORMER_TABLE}") if former is not None else None
    shipped = parse_roles(text, f"{label}:{ROLES_REL}")
    own_rel = project_roles_rel(instance_rel)
    own = read(own_rel)
    return parse_project_roles(own, f"{label}:{own_rel}", shipped) if own is not None else shipped


def rel_in_table(table: RoleTable, name: str, instance_rel: str) -> str | None:
    """A project- or instance-root row's project-relative path (a directory keeps its trailing /); else None."""
    found = table.roles.get(name)
    if found is None:
        return None
    root = table.roots[found.root]
    if root == "project_root":
        return found.path
    if root == "instance_root":
        prefix = instance_rel.strip("/")
        return f"{prefix}/{found.path}" if prefix else found.path
    return None


def candidates_at(name: str, read: Callable[[str], str | None], instance_rel: str, head_rel: str, label: str) -> list[str]:
    """The ref's own row alone when its table parses and holds the role, else [FORMER path, head_rel]."""
    try:
        table = table_from(read, instance_rel, label)
    except PathRoleError:
        table = None
    own = rel_in_table(table, name, instance_rel) if table is not None else None
    if own is not None:
        return [own]
    former = FORMER.get(name)
    return [former, head_rel] if former is not None else [head_rel]
