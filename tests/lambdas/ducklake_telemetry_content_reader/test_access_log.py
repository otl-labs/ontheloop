"""access_log.write: the closed field set, the masked role name, never an ARN, account id, session name or text."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import src.lambdas.ducklake_telemetry_content_reader.handler as h
from src.common import ducklake_runtime as rt
from src.lambdas.ducklake_telemetry_content_reader import access_log
from src.telemetry.identity import _assemble_ulid

pytestmark = pytest.mark.unit


def caller_event(body: dict[str, Any] | str, role: str = "PlatformDev") -> dict[str, Any]:
    account = "".join(["1234", "5678", "9012"])
    arn = f"arn:aws:sts::{account}:assumed-role/{role}/someone"
    return {
        "body": body if isinstance(body, str) else json.dumps(body),
        "requestContext": {"authorizer": {"iam": {"accountId": account, "userArn": arn}}},
    }


_FIELDS = {"event", "role", "verb", "status", "session_id", "day_from", "day_to", "rows", "masked_bytes", "mask_counts"}
_FIELDS |= {"request_id", "session_ids"}


def _line(capsys: pytest.CaptureFixture[str]) -> dict:
    (out,) = capsys.readouterr().out.splitlines()
    return json.loads(out)


def test_line_has_the_closed_field_set_and_no_identity_values(capsys: pytest.CaptureFixture[str]) -> None:
    access_log.write(
        caller_event({}), "transcript_row_masked", 200, 1, 12, {"ACCOUNT_ID": 1}, "req-1", "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    )
    line = _line(capsys)
    assert set(line) == _FIELDS and line["event"] == "telemetry_content_read" and line["role"] == "PlatformDev"
    text = json.dumps(line)
    assert "arn:" not in text and "someone" not in text and "".join(["1234", "5678", "9012"]) not in text


def test_role_is_masked_and_missing_identity_is_unknown(capsys: pytest.CaptureFixture[str]) -> None:
    session_like = "dev_" + "information" + "_hub"
    access_log.write(caller_event({}, role=session_like), "unknown", 400, 0, 0, {}, None, None)
    assert _line(capsys)["role"] == "[REDACTED:SSO_HUB_PROFILE]"
    for event in ({}, {"requestContext": {}}, None, {"requestContext": {"authorizer": {"iam": {"userArn": "x"}}}}):
        access_log.write(event, "unknown", 400, 0, 0, {}, None, None)
        assert _line(capsys)["role"] == "unknown"


def _rest_event(arn: str, *, api_id: str | None = "abc123", method: str | None = "POST", extra: dict | None = None) -> dict:
    account = "".join(["1234", "5678", "9012"])
    context: dict[str, Any] = {"identity": {"accountId": account, "userArn": arn}}
    if api_id:
        context["apiId"] = api_id
    event: dict[str, Any] = {"body": "{}", "requestContext": {**context, **(extra or {})}}
    if method:
        event["httpMethod"] = method
    return event


def test_rest_and_function_url_shapes_yield_the_caller_name(capsys: pytest.CaptureFixture[str]) -> None:
    account = "".join(["1234", "5678", "9012"])
    session_arn = f"arn:aws:iam::{account}:user/agent-platform-session"
    access_log.write(_rest_event(session_arn), "v", 200, 0, 0, {}, None, None)
    assert _line(capsys)["role"] == "agent-platform-session"
    access_log.write(_rest_event(session_arn, extra={"authorizer": {}}), "v", 200, 0, 0, {}, None, None)
    assert _line(capsys)["role"] == "agent-platform-session"
    access_log.write(caller_event({}, role="PlatformDev"), "v", 200, 0, 0, {}, None, None)
    assert _line(capsys)["role"] == "PlatformDev"


def test_mixed_absent_and_malformed_shapes_are_unknown(capsys: pytest.CaptureFixture[str]) -> None:
    account = "".join(["1234", "5678", "9012"])
    arn = f"arn:aws:iam::{account}:user/agent-platform-session"
    both = _rest_event(arn, extra={"authorizer": {"iam": {"accountId": account, "userArn": arn}}})
    no_method = _rest_event(arn, method=None)
    no_api = _rest_event(arn, api_id=None)
    malformed = _rest_event("not-an-arn")
    for event in (both, no_method, no_api, malformed, _rest_event(""), {"requestContext": "not-a-dict"}):
        access_log.write(event, "v", 400, 0, 0, {}, None, None)
        assert _line(capsys)["role"] == "unknown"


def test_window_read_logs_its_days_and_no_session(capsys: pytest.CaptureFixture[str]) -> None:
    access_log.write(
        caller_event({}), "transcript_window_search_masked", 200, 2, 9, {}, "req-2", None, "2026-12-18", "2026-12-20"
    )
    line = _line(capsys)
    assert set(line) == _FIELDS and line["session_id"] is None
    assert (line["day_from"], line["day_to"]) == ("2026-12-18", "2026-12-20")
    access_log.write(caller_event({}), "transcript_row_masked", 200, 1, 1, {}, None, "01ARZ3NDEKTSV4RRFFQ69G5FAV")
    line = _line(capsys)
    assert line["day_from"] is None and line["day_to"] is None


def test_write_never_raises(capsys: pytest.CaptureFixture[str]) -> None:
    access_log.write({}, "v", 200, 0, 0, {"x": object()}, None, None)  # type: ignore[dict-item]
    line = _line(capsys)
    assert line["role"] == "unknown" and line["event"] == "telemetry_content_read"


def test_last_rows_read_logs_every_session_asked_for(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", rt.TELEMETRY_PROD_DATA_PATH)

    def asked(age_days: int) -> list[str]:
        started = int((datetime.now(timezone.utc) - timedelta(days=age_days)).timestamp() * 1000)
        return [_assemble_ulid(started, n.to_bytes(10, "big")) for n in (1, 2)]

    for age, expected in ((1, 200), (120, 404)):
        ids = asked(age)
        unknown: dict[str, Any] = {"event_id": None, "stored": False, "conflicted_grain_keys": []}
        rows = [{"session_id": i, **unknown} for i in ids]
        monkeypatch.setattr(h, "_reads", lambda *a, _rows=rows: lambda query: _rows)
        payload = {"action": "named_read", "verb": "transcript_last_rows_masked", "params": {"session_ids": ids}}
        capsys.readouterr()
        response = h.handler(caller_event(payload), None)
        (line,) = [json.loads(ln) for ln in capsys.readouterr().out.splitlines() if '"telemetry_content_read"' in ln]
        assert response["statusCode"] == line["status"] == expected
        assert set(line) == _FIELDS and line["session_ids"] == ids and line["session_id"] is None
