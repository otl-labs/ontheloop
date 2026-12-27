"""rec-5589's schema and instance split: a contract's schema half holds none of this repository's own rows."""

from __future__ import annotations

from typing import Any

import yaml

from scripts.paths import contract
from scripts.settings.current_homes import load_current_homes


def _registry() -> dict[str, Any]:
    return yaml.safe_load(contract("project-configuration.yaml").read_text(encoding="utf-8"))


def _keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        return {str(k) for k in node}.union(*(_keys(v) for v in node.values()))
    return set().union(*(_keys(v) for v in node)) if isinstance(node, list) else set()


def test_settings_registry_schema_has_no_instance_rows() -> None:
    body = _registry()
    assert not {"this_repository", "current_home", "owning_item"} & _keys(body)
    ids = [r["id"] for r in body["settings"]]
    homes = load_current_homes()
    assert ids and set(homes) == set(ids)
    assert any(e and e["current_home"] for e in homes.values())
