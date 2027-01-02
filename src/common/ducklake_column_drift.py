"""Compare the live columns of a DuckLake catalog with the declared schema (field_semantics). Pure: no I/O.

Which catalog a declared table belongs to comes from its own write_boundary, and its physical names from the declared
history_table and current_table, so the comparison carries no table, account or catalog-engine name of its own.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.common.ducklake_control_tables import is_control_table
from src.common.ducklake_maintenance_scope import ClassifiedTable, build_registry

OPS = "ops"
TELEMETRY = "telemetry"
CATALOGS = (OPS, TELEMETRY)
_TELEMETRY_BOUNDARIES = frozenset({"telemetry_append", "registration"})

LiveTables = Mapping[str, Mapping[str, Mapping[str, Any]]]
Pending = Mapping[str, Mapping[str, list[str]]]


@dataclass(frozen=True)
class ColumnDrift:
    """findings open the alarm; notes are printed only. Both are sorted 'catalog.table: text' lines."""

    findings: tuple[str, ...]
    notes: tuple[str, ...]


def _expected(catalog: str, row: ClassifiedTable, spec: Mapping[str, Any]) -> bool:
    """True when the declared table must exist in this catalog."""
    if is_control_table(row.table_id):
        return True
    if spec.get("write_boundary") in _TELEMETRY_BOUNDARIES:
        return catalog == TELEMETRY
    return catalog == OPS and spec.get("status") == "live"


def _compare_table(
    live: Mapping[str, Mapping[str, Any]], declared: Mapping[str, Mapping[str, Any]], pending: frozenset[str]
) -> tuple[list[str], list[str]]:
    findings: list[str] = []
    notes: list[str] = []
    looser: list[str] = []
    for name, column in declared.items():
        if name not in live:
            (notes if name in pending else findings).append(
                f"column {name} is declared, not live" + (" (pending_reconcile)" if name in pending else "")
            )
            continue
        if name in pending:
            notes.append(f"column {name} is live and still listed in pending_reconcile")
        want, have = str(column["sql_type"]), str(live[name]["type"])
        if want.upper() != have.upper():
            findings.append(f"column {name} is declared {want}, live {have}")
        declared_nullable = bool(column.get("nullable", True))
        if declared_nullable and not live[name]["nullable"]:
            findings.append(f"column {name} is declared nullable, live NOT NULL")
        elif not declared_nullable and live[name]["nullable"]:
            looser.append(name)
    if looser:  # the engine adds a column without constraints, and the event tables' DDL holds only the key columns NOT NULL
        notes.append(f"declared NOT NULL, live nullable: {', '.join(sorted(looser))}")
    findings.extend(f"column {name} is live, not declared" for name in live if name not in declared)
    return findings, notes


def compare_catalog(catalog: str, live: LiveTables, semantics: dict[str, Any], pending: Pending) -> ColumnDrift:
    """One catalog's drift. pending is {table_id: {'history': [...], 'current': [...]}}, the columns whose ALTER is owed."""
    if catalog not in CATALOGS:
        raise ValueError(f"unknown catalog {catalog!r}: expected one of {CATALOGS}")
    tables = semantics.get("ops_tables", {})
    registry = build_registry(semantics)
    findings: list[str] = []
    notes: list[str] = []
    for physical, row in registry.items():
        spec = tables.get(row.table_id)
        if spec is None:  # the smoke-harness pair declares its columns outside ops_tables
            continue
        if physical not in live:
            expected = _expected(catalog, row, spec)
            if expected:
                findings.append(f"{catalog}.{physical}: declared table is absent")
            continue
        owed = frozenset((pending.get(row.table_id) or {}).get("current" if row.side == "current" else "history") or ())
        found, noted = _compare_table(live[physical], spec["columns"], owed)
        findings.extend(f"{catalog}.{physical}: {text}" for text in found)
        notes.extend(f"{catalog}.{physical}: {text}" for text in noted)
    notes.extend(f"{catalog}.{physical}: live table no contract registers" for physical in live if physical not in registry)
    return ColumnDrift(tuple(sorted(findings)), tuple(sorted(notes)))
