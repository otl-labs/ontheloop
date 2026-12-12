"""The reconcile gate's origin/main read of the sidecar, found through origin/main's own role table (rec-6215)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common
from scripts.paths import PathRoleError, role_rel
from scripts.paths.roles import ROLES_REL, parse_roles


def base_sidecar_rel(root: Path) -> str:
    """The sidecar's path at origin/main; the head role path when that table is absent, unparseable, lacks the row,
    or the row is not a project-root file."""
    head = role_rel("field_semantics_static")
    result = _common.run(
        ["git", "show", f"origin/main:{ROLES_REL}"], capture_output=True, text=True, encoding="utf-8", cwd=root
    )
    if result.returncode != 0:
        return head
    try:
        table = parse_roles(result.stdout, f"origin/main:{ROLES_REL}")
    except PathRoleError:
        return head
    row = table.roles.get("field_semantics_static")
    if row is None or table.roots.get(row.root) != "project_root" or row.path.endswith("/"):
        return head
    return row.path


def base_sidecar(root: Path) -> dict[str, Any] | None:
    """The sidecar as origin/main holds it; None when it is absent, unparseable or not a mapping."""
    result = _common.run(
        ["git", "show", f"origin/main:{base_sidecar_rel(root)}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=root,
    )
    if result.returncode != 0:
        return None
    try:
        doc = yaml.safe_load(result.stdout)
    except yaml.YAMLError:
        return None
    return doc if isinstance(doc, dict) else None
