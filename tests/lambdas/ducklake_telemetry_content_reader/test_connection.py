"""The content reader's warm connection: its own memory limit and settings, and a new one after an out-of-memory read."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

import pytest

import src.lambdas.ducklake_telemetry_content_reader.handler as h
from src.common import ducklake_event_reads as ev
from src.common import ducklake_runtime as rt
from src.telemetry.identity import _assemble_ulid

pytestmark = pytest.mark.unit

_ROW = {
    "content": "hello",
    "content_uri": None,
    "content_sha256": "0" * 64,
    "content_bytes": 5,
    "content_omitted_reason": None,
    "compared_versions": 1,
}


_FILES_NOT_KEPT = ["SET enable_external_file_cache=false", "SET disable_parquet_prefetching=true"]


class RecordingCon:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> RecordingCon:
        self.statements.append(sql)
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [(1,)]

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[RecordingCon]]:
    rt.reset_warm_connection()
    ev._INTERRUPTED_SLOTS.clear()
    cons: list[RecordingCon] = []

    def open_connection(**_: Any) -> RecordingCon:
        cons.append(RecordingCon())
        return cons[-1]

    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", rt.TELEMETRY_PROD_DATA_PATH)
    monkeypatch.setenv("TELEMETRY_DSN_PARAMETER", "/reader/dsn")
    monkeypatch.setattr(rt, "open_connection", open_connection)
    monkeypatch.setattr(rt, "fetch_dsn", lambda *a, **k: {})
    yield cons
    rt.reset_warm_connection()
    ev._INTERRUPTED_SLOTS.clear()


def _script(monkeypatch: pytest.MonkeyPatch, *errors: Exception) -> None:
    pending = list(errors)

    def execute_entry(*_: Any) -> list[dict[str, Any]]:
        if pending:
            raise pending.pop(0)
        return [dict(_ROW)]

    monkeypatch.setattr(ev, "execute_entry", execute_entry)


def _read() -> tuple[int, dict[str, Any]]:
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    params = {
        "session_id": _assemble_ulid(now_ms - 86_400_000, (7).to_bytes(10, "big")),
        "producer": "claude_code",
        "event_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "parser_version": 3,
        "offset": 0,
        "max_bytes": 1000,
    }
    arn = "arn:aws:sts::" + "1234" * 3 + ":assumed-role/PlatformDev/someone"
    event = {
        "body": json.dumps({"action": "named_read", "verb": "transcript_row_masked", "params": params}),
        "requestContext": {"authorizer": {"iam": {"accountId": "1234" * 3, "userArn": arn}}},
    }
    response = h.handler(event)
    return response["statusCode"], json.loads(response["body"])


def _duckdb_error(module: str, name: str) -> Exception:
    return type(name, (Exception,), {"__module__": module})("failed to pin block")


def test_out_of_memory_closes_the_warm_connection(opened: list[RecordingCon], monkeypatch: pytest.MonkeyPatch) -> None:
    _script(monkeypatch, _duckdb_error("_duckdb", "OutOfMemoryException"))
    status, body = _read()
    assert (status, body["error_type"], body["error_class"]) == (500, "unmapped", "OutOfMemoryException")
    assert [con.closed for con in opened] == [True]
    assert _read()[0] == 200 and [con.closed for con in opened] == [True, False]


@pytest.mark.parametrize("module, name", [("_duckdb", "BinderException"), ("elsewhere", "OutOfMemoryException")])
def test_other_unmapped_errors_keep_the_warm_connection(
    opened: list[RecordingCon], monkeypatch: pytest.MonkeyPatch, module: str, name: str
) -> None:
    _script(monkeypatch, _duckdb_error(module, name))
    assert _read()[1]["error_type"] == "unmapped"
    assert _read()[0] == 200 and [con.closed for con in opened] == [False]


def test_the_connection_opens_with_the_content_readers_own_limit(
    opened: list[RecordingCon], monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch)
    monkeypatch.setattr(h.kept_files, "keeps", lambda *_: False)
    assert _read()[0] == 200
    assert opened[0].statements == [
        "SET memory_limit='800MB'",
        "SET temp_directory='/tmp/telemetry-spill'",
        "SET max_temp_directory_size='300MB'",
        "SET enable_external_file_cache=false",
        "SET disable_parquet_prefetching=true",
        *_FILES_NOT_KEPT,
    ]


def test_every_read_sets_the_connection_for_its_own_verb_and_day(
    opened: list[RecordingCon], monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch)
    asked: list[tuple[str, str | None]] = []
    answers = [True, False]

    def keeps(verb: str, sid: str | None) -> bool:
        asked.append((verb, sid))
        return answers.pop(0)

    monkeypatch.setattr(h.kept_files, "keeps", keeps)
    assert _read()[0] == 200
    kept = opened[0].statements[5:]
    assert _read()[0] == 200 and len(opened) == 1
    assert kept[-2:] == ["SET disable_parquet_prefetching=false", "SET enable_external_file_cache=true"]
    assert opened[0].statements[-2:] == _FILES_NOT_KEPT
    assert [verb for verb, _ in asked] == ["transcript_row_masked"] * 2 and all(sid for _, sid in asked)
