"""Where a role's path sat at another commit (rec-6113).

Pure, no subprocess: callers pass a reader of one commit's text. FORMER holds each moved role's path before its move; the
shipped role table's own old path is roles.FORMER_TABLE. A ref whose table is missing or unparseable
falls back to FORMER, then to head's path, so a tree without a role table (a fixture repository) still finds its files.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from ontheloop.paths.roles import FORMER_TABLE, PathRoleError, RoleTable, UnknownRole, table_from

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


def rel_or(rel_of: Callable[[str], str], name: str, default: str) -> str:
    """rel_of(name), or default for a role it cannot turn into a path."""
    try:
        return rel_of(name)
    except PathRoleError:
        return default


def tree_rel(read: Callable[[str], str | None], instance_rel: str, label: str) -> Callable[[str], str]:
    """role_rel over the role tables that read() finds in one tree; the function it returns raises, this one does not."""
    table: RoleTable | None = None
    problem = f"{label}: no role table"
    try:
        table = table_from(read, instance_rel, label)
    except PathRoleError as exc:
        problem = str(exc)

    def rel_of(name: str) -> str:
        if table is None:
            raise PathRoleError(problem)
        if name not in table.roles:
            raise UnknownRole(f"{label}: unknown role {name!r}")
        rel = rel_in_table(table, name, instance_rel)
        if rel is None:
            raise PathRoleError(f"{label}: role {name!r} has no path in the project")
        return rel

    return rel_of


__all__ = ["FORMER", "FORMER_TABLE", "candidates_at", "rel_in_table", "rel_or", "table_from", "tree_reader", "tree_rel"]
