"""Contract schema pointers name a path role, never the role's path (Decision 301 cl.4-5; rec-6218)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.paths import role, role_rel, role_table

_ROOT = Path(__file__).resolve().parents[3]
_CONTRACTS = _ROOT / "docs" / "contracts"


def _contracts() -> list[tuple[str, dict[str, Any]]]:
    out = []
    for path in sorted(_CONTRACTS.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            out.append((path.name, data))
    return out


def _projects_to(data: dict[str, Any]) -> dict[str, Any] | None:
    contract = data.get("contract")
    found = contract.get("projects_to") if isinstance(contract, dict) else None
    return found if isinstance(found, dict) else None


def _substrate_pointers() -> list[tuple[str, Any]]:
    data = yaml.safe_load((_CONTRACTS / "storage-substrate.yaml").read_text(encoding="utf-8"))
    return [(name, spec["field_semantics"]) for name, spec in data["tables"].items() if "field_semantics" in spec]


def _anchor_resolves(role_name: str, anchor: str) -> bool:
    node: Any = yaml.safe_load(role(role_name).read_text(encoding="utf-8"))
    for part in anchor.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def test_projects_to_names_a_registered_role() -> None:
    named = [
        (name, pt["artifact_role"]) for name, data in _contracts() if (pt := _projects_to(data)) and "artifact_role" in pt
    ]
    assert len(named) >= 9
    assert "field_semantics" in role_table()
    assert [(n, r) for n, r in named if r != "field_semantics"] == []


def test_no_projects_to_quotes_a_role_path() -> None:
    paths = {role_rel(name) for name, r in role_table().items() if r.root == "project"}
    quoted = [
        (name, pt["artifact"]) for name, data in _contracts() if (pt := _projects_to(data)) and pt.get("artifact") in paths
    ]
    assert quoted == []
    retired = [name for name, data in _contracts() if (pt := _projects_to(data)) and "artifact" in pt]
    assert retired == []


def test_substrate_schema_pointers_resolve() -> None:
    pointers = _substrate_pointers()
    assert len(pointers) >= 5
    bad = [
        (where, ptr)
        for where, ptr in pointers
        if not (isinstance(ptr, dict) and set(ptr) == {"role", "anchor"} and _anchor_resolves(ptr["role"], ptr["anchor"]))
    ]
    assert bad == []


@pytest.mark.parametrize("anchor", ["tables", "ops_tables.no_such_table"])
def test_a_dead_anchor_is_caught(anchor: str) -> None:
    assert not _anchor_resolves("field_semantics", anchor)
