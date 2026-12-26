"""Who owns the absence of a telemetry column nothing writes (rec-6782): the one reader of role telemetry_field_owners.

The four telemetry contracts ship, so their realization blocks only list such columns, under unproduced or retired. The file
names this repository's owner of each: {table: {column: owner}}. owned_block() puts the two together again, owner by owner,
which is the form that rules R1 to R7 of validate_telemetry_field_realization, scripts.telemetry_verify and the fact index
read. A column with no owner, and an owner whose column the contract does not list, are gaps: they are named, never dropped.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from scripts.paths import role_rel

ROLE = "telemetry_field_owners"
PLACEMENTS = ("unproduced", "retired")
GAPS = "owner_gaps"


class FieldOwnersError(ValueError):
    """The owners file cannot be read as {table: {column: owner}}."""


def load_owners(root: Path) -> dict[str, dict[str, str]]:
    rel = role_rel(ROLE)
    try:
        data = yaml.safe_load((root / rel).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise FieldOwnersError(f"could not read {rel}: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"owners"} or not isinstance(data["owners"], dict) or not data["owners"]:
        raise FieldOwnersError(f"{rel}: must hold one non-empty mapping, owners")
    for table, columns in data["owners"].items():
        if not isinstance(columns, dict) or not columns:
            raise FieldOwnersError(f"{rel}: owners.{table} must be a non-empty mapping of column to owner")
        for column, owner in columns.items():
            if not isinstance(column, str) or not isinstance(owner, str):
                raise FieldOwnersError(f"{rel}: owners.{table}.{column} must be a string")
    return data["owners"]


def owned_block(table: str, block: Mapping[str, Any], owners: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """The contract's block with unproduced and retired keyed by owner, and every gap between contract and file under GAPS."""
    named = owners.get(table) or {}
    out = dict(block)
    listed: set[str] = set()
    for placement in PLACEMENTS:
        by_owner: dict[str, list[str]] = {}
        for column in block.get(placement) or []:
            by_owner.setdefault(named.get(column, ""), []).append(column)
            listed.add(column)
        out[placement] = by_owner
    rel, stray = role_rel(ROLE), sorted(set(named) - listed)
    out[GAPS] = [f"{table}.{c}: listed as unwritten, but {rel} names no owner (R7)" for c in sorted(listed - set(named))]
    out[GAPS] += [f"{table}.{c}: {rel} names an owner, but the contract does not list it (R7)" for c in stray]
    return out


def owned_blocks(blocks: Mapping[str, Any], owners: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """owned_block for each table that has a block; an owner entry for any other table is refused."""
    stray = sorted(set(owners) - {t for t, block in blocks.items() if block})
    if stray:
        raise FieldOwnersError(f"{role_rel(ROLE)}: no realization block for {stray}")
    return {table: owned_block(table, block, owners) if block else block for table, block in blocks.items()}
