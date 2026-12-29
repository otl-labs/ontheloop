"""The source registry: every id a rec's `source` or a telemetry row's `agent_type` may carry (Decision 66).

Two files, one list. The shipped part (role source_registry) holds the ids that shipped code and skills write; the
instance part (role source_registry_instance) holds this project's own agents and detectors and every legacy id. A
project with no instance part reads the shipped part alone. scripts.contract_rules.registry_values reads the same files
through source-lineage.yaml's registry_roles, for the generated accepted_values; it imports nothing from here, because
every check that parses a contract would then depend on this package.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.paths import role, role_rel, role_table

SHIPPED_ROLE = "source_registry"
INSTANCE_ROLE = "source_registry_instance"
ROLES = (SHIPPED_ROLE, INSTANCE_ROLE)


def part_rels() -> tuple[str, str]:
    """The two parts' paths in a source tree (this repository, a fixture or a rebuilt merge base), shipped first."""
    return role_table()[SHIPPED_ROLE].path, role_rel(INSTANCE_ROLE)


def part_paths(root: Path | None = None) -> tuple[Path, Path]:
    """(shipped, instance) files: under `root` when given, else of the active release and project."""
    if root is None:
        return role(SHIPPED_ROLE), role(INSTANCE_ROLE)
    shipped, instance = part_rels()
    return root / shipped, root / instance


def _read_part(path: Path) -> list[Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ValueError(f"{path} could not be read or parsed: {exc}") from exc
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"{path} has no entries list")
    return entries


def load_parts(shipped: Path, instance: Path) -> tuple[list[Any], list[Any]]:
    """The raw (shipped, instance) entries.

    A missing instance part reads as empty. A missing shipped part, or a part with no entries list, is a ValueError.
    """
    return _read_part(shipped), _read_part(instance) if instance.exists() else []


def combine(shipped: list[Any], instance: list[Any]) -> list[Any]:
    """Every entry of both parts, shipped first; ValueError when one id stands in both."""
    both = sorted(_ids(shipped) & _ids(instance))
    if both:
        raise ValueError(f"source registry ids {both} stand in both {' and '.join(part_rels())}")
    return [*shipped, *instance]


def load_entries(root: Path | None = None) -> list[Any]:
    return combine(*load_parts(*part_paths(root)))


def _ids(entries: list[Any]) -> set[str]:
    return {e["canonical_id"] for e in entries if isinstance(e, dict) and isinstance(e.get("canonical_id"), str)}


def registry_ids(entries: list[Any]) -> tuple[set[str], dict[str, str | None]]:
    """Split registry entries into the live ids and each legacy id's joins_to (or None).

    Malformed entries are skipped; check_source_registry reports them.
    """
    live: set[str] = set()
    legacy: dict[str, str | None] = {}
    for entry in entries:
        cid = entry.get("canonical_id") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or not cid:
            continue
        if entry.get("status") == "legacy":
            joins_to = entry.get("joins_to")
            legacy[cid] = joins_to if isinstance(joins_to, str) else None
        else:
            live.add(cid)
    return live, legacy
