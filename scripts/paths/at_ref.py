"""Where a role's path sat at another commit (rec-6113).

Pure, no subprocess: callers read the commit's role table text themselves. FORMER holds each moved role's path before
its move, the one home of an old path in code; a ref whose table is missing or unparseable falls back to it, then to
head's path, so a tree without a role table (a fixture repository) still finds its files.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from scripts.paths.roles import PathRoleError, RoleTable, parse_roles

FORMER: Mapping[str, str] = MappingProxyType(
    {
        "verification_registry": "config/agent/verification_registry/",
        "known_red": "config/agent/verification_registry/known_red.yaml",
    }
)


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


def candidates_at(name: str, roles_text: str | None, instance_rel: str, head_rel: str, label: str) -> list[str]:
    """The ref's own row alone when its table parses and holds the role, else [FORMER path, head_rel]."""
    if roles_text:
        try:
            own = rel_in_table(parse_roles(roles_text, label), name, instance_rel)
        except PathRoleError:
            own = None
        if own is not None:
            return [own]
    former = FORMER.get(name)
    return [former, head_rel] if former is not None else [head_rel]
