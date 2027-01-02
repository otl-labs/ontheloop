"""The comparison against a real DuckLake engine on a local file catalog: the repository's own DDL reads as no drift, and
each kind of real change reads as its finding (rec-8195). No cloud, account or Postgres catalog is involved."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.common import ducklake_control_tables as ctl
from src.common import ducklake_tables as tables
from src.common import ducklake_telemetry_provision as provision
from src.common.ducklake_column_drift import OPS, TELEMETRY, ColumnDrift, compare_catalog
from src.common.ducklake_live_columns import read_live_columns
from src.common.ducklake_scd2_schema import CATALOG_ALIAS, load_field_semantics

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")
pytestmark = pytest.mark.integration
SEM = load_field_semantics()


@pytest.fixture
def con(tmp_path: Path, _allow_network_for_integration: None) -> Any:
    connection = duckdb.connect()
    try:
        connection.execute("INSTALL ducklake; LOAD ducklake")
    except Exception as exc:  # noqa: BLE001
        pytest.fail(f"ducklake extension could not load: {exc}")
    connection.execute("SET ducklake_default_data_inlining_row_limit=0")
    connection.execute(f"ATTACH 'ducklake:{tmp_path / 'cat.ducklake'}' AS {CATALOG_ALIAS} (DATA_PATH '{tmp_path / 'data'}')")
    yield connection
    connection.close()


def _drift(con: Any, catalog: str) -> ColumnDrift:
    return compare_catalog(catalog, read_live_columns(con), SEM, {})


def _create_ops(con: Any) -> None:
    for name, spec in SEM["ops_tables"].items():
        if spec.get("status") == "live" and not ctl.is_control_table(name):
            tables.create_scd2_tables(con, table=name)
    tables.create_control_table(con, table="ops_entity_counters")


def test_tables_made_by_our_own_ddl_read_as_no_drift(con: Any) -> None:
    _create_ops(con)
    assert _drift(con, OPS) == ColumnDrift((), ())


def test_telemetry_tables_made_by_our_own_ddl_read_as_no_drift(con: Any) -> None:
    provision.create_telemetry_tables(con, semantics=SEM)
    drift = _drift(con, TELEMETRY)
    assert drift.findings == ()
    assert all("declared NOT NULL, live nullable: " in note for note in drift.notes)


def test_each_real_change_is_its_finding(con: Any) -> None:
    _create_ops(con)
    table = f"{CATALOG_ALIAS}.ops_entity_counters"
    con.execute(f"ALTER TABLE {table} ADD COLUMN stray VARCHAR")
    con.execute(f"ALTER TABLE {CATALOG_ALIAS}.ops_decisions_current DROP COLUMN problem")
    con.execute(f"ALTER TABLE {table} ALTER COLUMN current_value DROP NOT NULL")
    con.execute(f"DROP TABLE {CATALOG_ALIAS}.ops_recommendations_history")
    assert _drift(con, OPS).findings == (
        "ops.ops_decisions_current: column problem is declared, not live",
        "ops.ops_entity_counters: column stray is live, not declared",
        "ops.ops_recommendations_history: declared table is absent",
    )
    assert _drift(con, OPS).notes == ("ops.ops_entity_counters: declared NOT NULL, live nullable: current_value",)
