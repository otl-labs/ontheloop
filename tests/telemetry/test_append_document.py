"""execute_prepared's one JSON document on real DuckDB: one statement per table whatever the row count, every column type
stored as one typed parameter per cell stores it, and a value its type cannot hold refused."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.telemetry.append import EventTableSpec, PreparedBatch, execute_prepared  # noqa: E402
from tests.fixtures.turn_capture_ducklake import load_specs  # noqa: E402

_EDGE_VALUES: dict[str, list[Any]] = {
    "VARCHAR": [
        "",
        "null",
        "1e5",
        "\x00a\x00",
        "\u00e9\U0001f600\u2028\uffff",
        "\\u0041 \\ \" ' \r\n\t\x01\x7f",
        '{"a": [1]}',
        "?",
        " x ",
    ],
    "BIGINT": [0, -1, 2**63 - 1, -(2**63), 2**53 + 1],
    "DOUBLE": [0.0, -0.0, 0.1, 1 / 3, 1e308, 5e-324, 1e22, -1.7976931348623157e308],
    "BOOLEAN": [True, False],
    "VARCHAR[]": [[], ["a", "", "\x00", '"'], ["null"]],
    "TIMESTAMP WITH TIME ZONE": [
        datetime(1970, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 3, 29, 1, 30, 0, 1000, tzinfo=timezone.utc),
        datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=timezone.utc),
    ],
}


def _edge_rows(spec: EventTableSpec) -> list[dict[str, Any]]:
    rows = []
    for index in range(max(len(values) for values in _EDGE_VALUES.values()) + 2):
        row: dict[str, Any] = {}
        for column, sql_type in spec.columns.items():
            values = [*_EDGE_VALUES[sql_type], None]
            if index <= len(values):  # one past the last value: the column is absent from the row
                row[column] = values[index % len(values)]
        day = datetime(2026, 9, 25, 10, tzinfo=timezone.utc)
        row.update(event_id=f"{index:026d}", producer="p", parser_version=1, session_started_at=day)
        rows.append(row)
    return rows


def _table_con(spec: EventTableSpec) -> Any:
    connection = duckdb.connect()
    connection.execute("SET TimeZone='UTC'")
    connection.execute(f"CREATE TABLE {spec.table} ({', '.join(f'{c} {t}' for c, t in spec.columns.items())})")
    return connection


def _stored(connection: Any, spec: EventTableSpec) -> str:
    return repr(connection.execute(f"SELECT * FROM {spec.table} ORDER BY event_id").fetchall())  # repr: -0.0 is not 0.0


def _batch(spec: EventTableSpec, rows: list[dict[str, Any]]) -> PreparedBatch:
    return PreparedBatch(table_spec=spec, rows=rows, submitted=len(rows), collapsed=0)


class _Recorder:
    """A real connection that keeps each MERGE's text and parameters."""

    def __init__(self, real: Any) -> None:
        self._real = real
        self.merges: list[tuple[str, list[Any]]] = []

    def execute(self, sql: str, *args: Any) -> Any:
        if sql.startswith("MERGE"):
            self.merges.append((sql, *args))
        return self._real.execute(sql, *args)


@pytest.mark.parametrize("table", sorted(load_specs()))
def test_merge_binds_one_document_parameter_per_table(table: str) -> None:
    spec = load_specs()[table]
    rows = _edge_rows(spec)
    recorder = _Recorder(_table_con(spec))
    assert execute_prepared(recorder, _batch(spec, rows[:1]), catalog="memory").inserted == 1
    assert execute_prepared(recorder, _batch(spec, rows), catalog="memory").inserted == len(rows) - 1
    (one, _), (many, params) = recorder.merges
    assert one == many
    assert [type(value) for value in params] == [str, datetime, datetime]
    assert len(json.loads(params[0])) == len(rows)


@pytest.mark.parametrize("table", sorted(load_specs()))
def test_every_column_type_is_stored_as_one_parameter_per_cell_stored_it(table: str) -> None:
    """The oracle is a plain INSERT with one typed parameter per cell, the form every row stored before this came through."""
    spec = load_specs()[table]
    rows = _edge_rows(spec)
    prepared = _batch(spec, rows)
    per_cell, document = _table_con(spec), _table_con(spec)
    cells = ", ".join(f"CAST(? AS {sql_type})" for sql_type in spec.columns.values())
    for row in rows:
        per_cell.execute(f"INSERT INTO {table} VALUES ({cells})", [row.get(column) for column in spec.columns])
    assert execute_prepared(document, prepared, catalog="memory").inserted == len(rows)
    assert _stored(document, spec) == _stored(per_cell, spec)
    assert execute_prepared(per_cell, prepared, catalog="memory").inserted == 0


@pytest.mark.parametrize("bad", ["x", 2**63])
def test_a_value_its_type_cannot_hold_is_an_error_never_a_null(bad: Any) -> None:
    spec = load_specs()["telemetry_sessions"]
    connection = _table_con(spec)
    with pytest.raises(duckdb.Error):
        execute_prepared(connection, _batch(spec, [{**_edge_rows(spec)[0], "parser_version": bad}]), catalog="memory")
    assert connection.execute(f"SELECT count(*) FROM {spec.table}").fetchone() == (0,)


def test_an_unencodable_string_is_refused_without_quoting_the_document() -> None:
    """The handler logs an unmapped error's first line, and DuckDB's malformed-JSON error opens with the document's start."""
    spec = load_specs()["telemetry_sessions"]
    row = {**_edge_rows(spec)[0], "producer_version": "\ud800"}
    with pytest.raises(Exception) as caught:
        execute_prepared(_table_con(spec), _batch(spec, [row]), catalog="memory")
    assert next(iter(spec.columns)) not in str(caught.value)
