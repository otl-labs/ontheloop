"""The shipped form of a contract (rec-6738): its text without this repository's change history.

shipped_contract(name) is what a build calls: it refuses a contract whose release-classification row is not
release_schema_defaults (a split row still holds this repository's own content). shipped_form(name, text) is the change
itself, text in and text out. HISTORY lists become empty lists, so the strict models that require the key still load the
file. A shipped form is build output: never write one into the tree, where the lost-row guard reads the history.

A path is dotted keys from the top of the file; `*` is every value of a mapping or a list.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import yaml

from scripts import contract_rules
from scripts.checks.contracts import release_table
from scripts.paths import ProjectPaths, contract, contract_rel, current

HISTORY = ("amendment_log", "previous_versions", "fields.*.amendment_log")
# Blocks that hold this repository's own values, per contract. A path stays after its block has moved out, so that the
# block cannot come back unseen.
OWN_BLOCKS: dict[str, tuple[str, ...]] = {"project-configuration.yaml": ("settings.*.this_repository",)}
_HISTORY_KEYS = frozenset(spec.rsplit(".", 1)[-1] for spec in HISTORY)
_SHIPS = "release_schema_defaults"


class NotShippable(ValueError):
    """The contract has no shipped form as it stands."""


def _parse(name: str, text: str) -> dict[str, Any]:
    try:
        data = contract_rules.parse_yaml(text)
    except yaml.YAMLError as exc:
        raise NotShippable(f"{name}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("contract"), dict):
        raise NotShippable(f"{name}: no contract header, so not a contract")
    return data


def _sites(node: Any, parts: tuple[str, ...], at: str = "") -> Iterator[tuple[Any, Any, str]]:
    """(holder, key, path) of every value a path names; `*` is each value of a mapping or a list."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in list(items):
        if parts[0] not in ("*", key):
            continue
        path = f"{at}.{key}" if at else str(key)
        if len(parts) == 1:
            yield node, key, path
        else:
            yield from _sites(value, parts[1:], path)


def _stray_history(node: Any, at: str = "") -> Iterator[str]:
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        path = f"{at}.{key}" if at else str(key)
        if key in _HISTORY_KEYS and isinstance(value, list) and value:
            yield path
        else:
            yield from _stray_history(value, path)


def shipped_form(name: str, text: str) -> str:
    data = _parse(name, text)
    own = [path for spec in OWN_BLOCKS.get(name, ()) for _h, _k, path in _sites(data, tuple(spec.split(".")))]
    if own:
        raise NotShippable(f"{name}: holds this repository's own block at {own[0]} ({len(own)} in all)")
    for spec in HISTORY:
        for holder, key, path in _sites(data, tuple(spec.split("."))):
            if not isinstance(holder[key], list):
                raise NotShippable(f"{name}: {path} is not a list")
            holder[key] = []
    for path in _stray_history(data):
        raise NotShippable(f"{name}: change history at {path}, which HISTORY does not name")
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def shipped_contract(name: str, paths: ProjectPaths | None = None) -> str:
    """Read with contract(), not contract_schema(): a build ships the tree it builds, not the installed package's copy."""
    active = paths if paths is not None else current()
    row = release_table.load(active.project_root / release_table.CONTRACT_REL).resolve(contract_rel(name))
    if row is None or row.kind != "bucket" or row.bucket != _SHIPS:
        raise NotShippable(release_table.describe(contract_rel(name), row) + ": only a release_schema_defaults contract ships")
    return shipped_form(name, contract(name, active).read_text(encoding="utf-8"))
