"""read_live_columns: one server-owned metadata statement, the alias bound, and a loud refusal of an empty catalog."""

from __future__ import annotations

from typing import Any

import pytest

from scripts.telemetry_capture.read_route import TelemetryReader
from src.common.ducklake_live_columns import fetch_live_columns, read_live_columns
from src.common.ducklake_reader_client import DuckLakeReader
from src.common.ducklake_scd2_schema import DuckLakeRuntimeError

pytestmark = pytest.mark.unit


class _Con:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows, self.executed = rows, []

    def execute(self, sql: str, params: Any = None) -> _Con:
        self.executed.append((sql, params))
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


def test_shape_and_single_metadata_statement() -> None:
    con = _Con([("t", "a", "VARCHAR", "NO"), ("t", "b", "BIGINT", "YES")])
    assert read_live_columns(con, "cat") == {
        "t": {"a": {"type": "VARCHAR", "nullable": False}, "b": {"type": "BIGINT", "nullable": True}}
    }
    ((sql, params),) = con.executed
    assert "information_schema.columns" in sql and params == ["cat"]


def test_an_empty_catalog_raises() -> None:
    with pytest.raises(DuckLakeRuntimeError, match="no table"):
        read_live_columns(_Con([]))


@pytest.mark.parametrize("client", [DuckLakeReader, TelemetryReader])
def test_fetch_asks_either_reader_client_for_the_action(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(client, "_invoke", lambda self, payload: sent.append(payload) or {"ok": True, "tables": {"t": {}}})
    assert fetch_live_columns(object.__new__(client)) == {"t": {}}
    assert sent == [{"action": "live_columns"}]
