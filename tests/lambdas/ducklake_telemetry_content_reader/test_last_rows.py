"""transcript_last_rows_masked serving (no duckdb): params, the read window, masking before the cut, whole or named."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import src.lambdas.ducklake_telemetry_content_reader.handler as h
from src.common import ducklake_runtime as rt
from src.lambdas.ducklake_telemetry_content_reader import last_rows, masked
from src.sensitive_values import mask
from src.telemetry.identity import _assemble_ulid

pytestmark = pytest.mark.unit

_TOKEN = "ghp_" + "w" * 40


def _caller_event(body: dict[str, Any]) -> dict[str, Any]:
    account = "".join(["1234", "5678", "9012"])
    arn = f"arn:aws:sts::{account}:assumed-role/PlatformDev/someone"
    return {"body": json.dumps(body), "requestContext": {"authorizer": {"iam": {"accountId": account, "userArn": arn}}}}


def _ids(count: int, age_days: int = 1) -> list[str]:
    day = (datetime.now(timezone.utc) - timedelta(days=age_days)).replace(hour=12, minute=0, second=0, microsecond=0)
    return [_assemble_ulid(int(day.timestamp() * 1000), n.to_bytes(10, "big")) for n in range(count)]


def _row(session_id: str, text: str | None = "answer", at: int = 0, **over: Any) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "producer": "claude_code",
        "event_id": f"E{at}",
        "parser_version": 1,
        "event_timestamp": datetime(2026, 12, 20, 0, 0, at, tzinfo=timezone.utc),
        "purpose": "response",
        "origin": "agent",
        "content": text,
        "content_uri": None,
        "content_sha256": "0" * 64,
        "content_bytes": len((text or "").encode("utf-8")),
        "content_omitted_reason": None,
        "conflicted_grain_keys": [],
        "stored": True,
        **over,
    }


def _serve(rows: list[dict[str, Any]], ids: list[str], wanted: int = 4, remaining: Any = None) -> dict[str, Any]:
    (envelope,), _ = last_rows.serve_last_rows(rows, {"session_ids": ids, "last_rows": wanted}, remaining)
    return envelope


@pytest.fixture
def wiring(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The handler on the production pin with the connection replaced: state["rows"] is what the statement returns."""
    state: dict[str, Any] = {"opened": 0, "rows": []}
    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", rt.TELEMETRY_PROD_DATA_PATH)

    def reads(*_: Any) -> Any:
        state["opened"] += 1
        return lambda query: state["rows"]

    monkeypatch.setattr(h, "_reads", reads)
    return state


def _call(params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    payload = {"action": "named_read", "verb": last_rows.VERB, "params": params}
    response = h.handler(_caller_event(payload), None)
    return response["statusCode"], json.loads(response["body"])


def test_last_rows_param_errors_are_400_without_echo(wiring: dict[str, Any]) -> None:
    ids, hostile = _ids(2), "x'; DROP TABLE t; --"
    cases: list[tuple[str, Any]] = [
        ("session_ids", {}),
        ("session_ids", {"session_ids": hostile}),
        ("session_ids", {"session_ids": []}),
        ("session_ids", {"session_ids": _ids(51)}),
        ("session_ids", {"session_ids": [ids[0], hostile]}),
        ("session_ids", {"session_ids": [ids[0], ids[0]]}),
        ("session_ids", {"session_ids": [ids[0], _ids(2, age_days=2)[1]]}),
        ("last_rows", {"session_ids": ids, "last_rows": 0}),
        ("last_rows", {"session_ids": ids, "last_rows": 11}),
        ("last_rows", {"session_ids": ids, "last_rows": hostile}),
        ("pattern", {"session_ids": ids, "pattern": hostile}),
    ]
    for named, params in cases:
        status, body = _call(params)
        assert status == 400 and body["error_type"] == "named_read_input", params
        assert hostile not in json.dumps(body), params
        if named != "pattern":
            assert named in body["error"], (named, body["error"])
    assert wiring["opened"] == 0
    described = json.loads(h.handler({"action": "describe"})["body"])["verbs"][last_rows.VERB]["params_schema"]
    assert described["properties"]["session_ids"] == {"type": "array", "items": {"type": "string"}}
    assert described["properties"]["last_rows"] == {"type": "integer"} and described["required"] == ["session_ids"]


def test_last_rows_outside_the_read_window_are_404_before_any_connection(
    wiring: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    status, body = _call({"session_ids": _ids(2, age_days=92)})
    assert status == 404 and body["error_type"] == "outside_read_window" and wiring["opened"] == 0
    monkeypatch.setenv("TELEMETRY_META_SCHEMA", "not_production")
    status, body = _call({"session_ids": _ids(2)})
    assert status == 500 and body["error_type"] == "runtime" and wiring["opened"] == 0


def test_each_row_is_masked_whole_before_the_cut_and_carries_no_raw_hash() -> None:
    (sid,) = _ids(1)
    cap = last_rows.SESSION_TEXT_BYTES // 10
    for shift in range(0, len(_TOKEN), 7):
        text = "x " * ((cap // 2 - shift) // 2) + f"{_TOKEN} " + "y " * cap
        whole = mask(text, masked.PROFILE).text.encode("utf-8")
        (row,) = _serve([_row(sid, text)], [sid], wanted=10)["sessions"][0]["rows"]
        assert _TOKEN[:8] not in row["text"] and row["elided_bytes"] > 0
        assert row["masked_bytes"] == len(whole) and row["masked_sha256"] == hashlib.sha256(whole).hexdigest()
        assert "content_sha256" not in row and "step" not in row and "0" * 64 not in json.dumps(row)


def test_a_session_is_served_whole_or_named_as_unserved(monkeypatch: pytest.MonkeyPatch) -> None:
    ids = _ids(4)
    big, small, last, unknown = ids
    nothing: dict[str, Any] = {"event_id": None, "stored": False}
    rows = [_row(big, "a" * 3000, 0), _row(big, "b" * 3000, 1), _row(small, "short", 2), _row(last, None, 3, event_id=None)]
    rows.append(_row(unknown, None, **nothing))
    envelope = _serve(rows, ids)
    assert [(s["session_id"], len(s["rows"])) for s in envelope["sessions"]] == [(big, 2), (small, 1), (last, 0)]
    assert envelope["unserved"] == [] and envelope["not_found"] == [unknown]
    monkeypatch.setattr(masked, "SESSION_BUDGET_BYTES", 100)
    envelope = _serve(rows, ids)
    assert [(s["session_id"], len(s["rows"])) for s in envelope["sessions"]] == [(big, 2)]
    assert envelope["unserved"] == [small, last] and envelope["not_found"] == [unknown]
    monkeypatch.undo()
    envelope = _serve(rows, ids, remaining=lambda: masked.MIN_REMAINING_MS - 1.0)
    assert [s["session_id"] for s in envelope["sessions"]] == [big] and envelope["unserved"] == [small, last]


def test_a_cut_row_says_how_many_bytes_were_left_out(wiring: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    (sid,) = _ids(1)
    cap = last_rows.SESSION_TEXT_BYTES // 4
    wiring["rows"] = [_row(sid, "word " * cap)]
    status, body = _call({"session_ids": [sid]})
    (row,) = body["rows"][0]["sessions"][0]["rows"]
    assert status == 200 and len(row["text"].encode("utf-8")) <= cap
    assert row["elided_bytes"] > 0 and f"[elided {row['elided_bytes']} bytes of {row['masked_bytes']};" in row["text"]
    monkeypatch.setattr(h, "MAX_RESPONSE_BYTES", 10)
    status, body = _call({"session_ids": [sid]})
    assert status == 413 and "fewer session_ids or a smaller last_rows" in body["hint"]
