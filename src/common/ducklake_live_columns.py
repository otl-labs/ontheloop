"""The live columns of every table in the attached DuckLake catalog: server-owned metadata SQL, no row data (Decision 84 I-3).

Bundled by both reader functions, each of which serves it as the live_columns action; fetch_live_columns is that action's
caller. It names no table, catalog engine or
account, so it answers the same way over any catalog the connection attaches.
"""

from __future__ import annotations

from typing import Any

from src.common.ducklake_scd2_schema import CATALOG_ALIAS, DuckLakeRuntimeError

ACTION = "live_columns"
_LIVE_COLUMNS_SQL = (
    "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
    "WHERE table_catalog = ? AND table_schema = 'main' ORDER BY table_name, ordinal_position"
)


def read_live_columns(con: Any, catalog_alias: str = CATALOG_ALIAS) -> dict[str, dict[str, dict[str, Any]]]:
    """table -> column -> {type, nullable}. A catalog that answers no table raises: an empty read is never 'no drift'."""
    tables: dict[str, dict[str, dict[str, Any]]] = {}
    for table, column, data_type, nullable in con.execute(_LIVE_COLUMNS_SQL, [catalog_alias]).fetchall():
        tables.setdefault(str(table), {})[str(column)] = {"type": str(data_type), "nullable": str(nullable) == "YES"}
    if not tables:
        raise DuckLakeRuntimeError("live_columns read no table from the attached catalog")
    return tables


def fetch_live_columns(reader: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """The same answer through a reader client (DuckLakeReader or TelemetryReader). Raises on any non-200 (Decision 55)."""
    return dict(reader._invoke({"action": ACTION})["tables"])
