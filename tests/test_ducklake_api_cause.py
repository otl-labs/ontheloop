"""rec-6277: the access-log cause lookup for a failed DuckLake API answer. Fake logs client only; no network."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.common import ducklake_api_cause as cause

pytestmark = pytest.mark.unit

_ID = "11111111-2222-3333-4444-555555555555"
_ID2 = "66666666-7777-8888-9999-000000000000"
_ACCOUNT = "123456789012"  # pragma: allowlist secret


def _event(request_id=_ID, ts=1, **fields):
    line = {
        "requestId": request_id,
        "caller": f"arn:aws:iam::{_ACCOUNT}:user/agent-platform-session",
        "resourcePath": "/telemetry/content",
        "status": "500",
        "errorType": "INTEGRATION_FAILURE",
        "integrationStatus": "429",
        "integrationError": "-",
    }
    line.update(fields)
    return {"timestamp": ts, "message": json.dumps(line)}


class _Logs:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def filter_log_events(self, **kwargs):
        self.calls.append(kwargs)
        item = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        if isinstance(item, BaseException):
            raise item
        return item


class _Session:
    def __init__(self, logs):
        self.logs = logs

    def client(self, name, region_name=None):
        assert name == "logs"
        return self.logs


def _explain(pages):
    logs = _Logs(pages)
    return cause.explainer("eu-west-2", _Session(logs)), logs


def test_lookup_reports_cause_fields_without_caller():
    explain, logs = _explain([{"events": [_event()]}])
    text = explain([_ID], 1000.0)
    assert "status=500" in text and "errorType=INTEGRATION_FAILURE" in text
    assert "integrationStatus=429" in text and "resourcePath=/telemetry/content" in text
    assert "caller" not in text and _ACCOUNT not in text and "arn:" not in text
    assert logs.calls[0]["logGroupName"] == cause.LOG_GROUP
    assert _ID in logs.calls[0]["filterPattern"]


def test_only_integration_status_429_is_labelled_throttle():
    explain, _ = _explain([{"events": [_event(integrationStatus="200", status="500", errorType="X")]}])
    assert "throttled" not in explain([_ID], 1.0)
    explain, _ = _explain([{"events": [_event()]}])
    assert "Lambda throttled: reserved concurrency busy" in explain([_ID], 1.0)


def test_non_uuid_request_ids_are_dropped():
    explain, logs = _explain([{"events": [_event()]}])
    assert "no request id" in explain(['x") || ($.caller = "y', "nope"], 1.0)
    assert logs.calls == []
    explain, logs = _explain([{"events": [_event()]}])
    explain([_ID, "bad", _ID2], 1.0)
    pattern = logs.calls[0]["filterPattern"]
    assert _ID in pattern and _ID2 in pattern and "bad" not in pattern and pattern.count("||") == 1


def test_newest_line_wins_and_pages_are_followed():
    pages = [
        {"events": [_event(ts=1, status="502")], "nextToken": "t"},
        {"events": [_event(ts=9, status="500")]},
    ]
    explain, logs = _explain(pages)
    assert "status=500" in explain([_ID], 1.0)
    assert logs.calls[1]["nextToken"] == "t"


def test_pagination_stops_at_the_deadline(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(cause.time, "monotonic", lambda: clock["now"])

    def sleep(seconds):
        clock["now"] += seconds

    monkeypatch.setattr(cause.time, "sleep", sleep)
    logs = _Logs([{"events": [], "nextToken": "t"}])
    original = logs.filter_log_events

    def tick(**kwargs):
        clock["now"] += 4.0
        return original(**kwargs)

    logs.filter_log_events = tick
    text = cause.explainer("eu-west-2", _Session(logs))([_ID], 1.0)
    assert "no line yet" in text and clock["now"] <= 30.0
    assert len(logs.calls) < 20


def test_no_line_yet_names_the_request_ids(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(cause.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(cause.time, "sleep", lambda s: clock.update(now=clock["now"] + s))
    explain, logs = _explain([{"events": []}])
    text = explain([_ID], 1.0)
    assert text.startswith("API access log: no line yet for request id(s) ") and _ID in text
    assert len(logs.calls) > 1


class _Denied(Exception):
    def __init__(self):
        super().__init__(f"User: arn:aws:iam::{_ACCOUNT}:user/x is not authorized")
        self.response = {"Error": {"Code": "AccessDeniedException", "Message": "secret text"}}


def test_lookup_failure_reports_code_never_message():
    explain, _ = _explain([_Denied()])
    text = explain([_ID], 1.0)
    assert text == "API access log lookup failed: _Denied AccessDeniedException"
    assert _ACCOUNT not in text and "secret text" not in text


def test_integration_error_redacts_arns_and_account_ids():
    err = f"boom arn:aws:lambda:eu-west-2:{_ACCOUNT}:function:f acct {_ACCOUNT} https://abc123.execute-api.x.amazonaws.com/p"
    explain, _ = _explain([{"events": [_event(integrationError=err)]}])
    text = explain([_ID], 1.0)
    assert "integrationError=boom" in text and "[redacted]" in text
    assert not re.search(r"\d{12}", text) and "arn:" not in text and "http" not in text


def test_unshaped_values_are_dropped():
    explain, _ = _explain([{"events": [_event(status="5xx<script>", errorType="a b", resourcePath="x" * 300)]}])
    text = explain([_ID], 1.0)
    assert "status=" not in text and "errorType=" not in text and "resourcePath=" not in text


def test_log_group_matches_terraform():
    tf = (Path(__file__).resolve().parents[1] / "terraform" / "bootstrap" / "agent_ducklake_api.tf").read_text(
        encoding="utf-8"
    )
    assert f'name              = "{cause.LOG_GROUP}"' in tf


def test_unparseable_lines_are_skipped():
    events = [{"timestamp": 9, "message": "not json"}, {"timestamp": 8, "message": "[1]"}, _event(ts=1)]
    explain, _ = _explain([{"events": events}])
    assert "status=500" in explain([_ID], 1.0)
