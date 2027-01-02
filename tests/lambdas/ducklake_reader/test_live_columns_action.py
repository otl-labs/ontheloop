"""Both readers serve live_columns: schema only, one statement on the warm connection, no caller input (rec-8195)."""

from __future__ import annotations

import json
from typing import Any

import pytest

import src.lambdas.ducklake_reader.handler as ops
import src.lambdas.ducklake_telemetry_reader.handler as telemetry
from src.common import ducklake_event_reads as ev
from src.common import ducklake_runtime as rt

pytestmark = pytest.mark.unit
EXPECTED = {"t": {"a": {"type": "VARCHAR", "nullable": False}}}


class _Con:
    def __init__(self) -> None:
        self.reads: list[tuple[str, Any]] = []
        self._rows: list[tuple[Any, ...]] = []

    def execute(self, sql: str, params: Any = None) -> _Con:
        self._rows = [("t", "a", "VARCHAR", "NO")] if "information_schema.columns" in sql else [(1,)]
        if "information_schema.columns" in sql:
            self.reads.append((sql, params))
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows

    def fetchone(self) -> tuple[Any, ...]:
        return self._rows[0]

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _cold(monkeypatch: pytest.MonkeyPatch) -> Any:
    rt.reset_warm_connection()
    yield
    rt.reset_warm_connection()


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[_Con]:
    cons: list[_Con] = []

    def open_connection(**_: Any) -> _Con:
        cons.append(_Con())
        return cons[-1]

    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", rt.TELEMETRY_PROD_DATA_PATH)
    monkeypatch.setenv("TELEMETRY_DSN_PARAMETER", "p")
    monkeypatch.setattr(rt, "open_connection", open_connection)
    monkeypatch.setattr(rt, "fetch_dsn", lambda *_, **__: {"username": "u"})
    ev._INTERRUPTED_SLOTS.clear()
    return cons


@pytest.mark.parametrize(("handler", "alias"), [(ops, rt.CATALOG_ALIAS), (telemetry, rt.TELEMETRY_CATALOG_ALIAS)])
def test_live_columns_answers_the_schema_on_one_warm_connection(handler: Any, alias: str, opened: list[_Con]) -> None:
    for payload in ({"action": "live_columns"}, {"action": "live_columns", "table": "x", "sql": "DROP TABLE t"}):
        response = handler.handler({"body": json.dumps(payload)})
        body = json.loads(response["body"])
        assert response["statusCode"] == 200 and body["tables"] == EXPECTED
        assert set(body) == {"ok", "meta_schema", "tables"}
    assert len(opened) == 1 and len(opened[0].reads) == 2
    assert {(sql, tuple(params)) for sql, params in opened[0].reads} == {(opened[0].reads[0][0], (alias,))}


@pytest.mark.parametrize("handler", [ops, telemetry])
def test_an_unknown_action_answers_400_with_the_action_list(handler: Any) -> None:
    response = handler.handler({"body": json.dumps({"action": "nope"})})
    assert response["statusCode"] == 400 and "live_columns" in json.loads(response["body"])["actions"]
