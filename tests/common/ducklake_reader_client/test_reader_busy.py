"""rec-5913: the client retries a throttled reader (429, API Gateway default 500) and a dropped connection.

HEAVY-DEP MARKER MODULE: the SigV4 path needs boto3/requests/botocore, so the module-level boto3 import makes
--collect-only fail where they are absent and the fast tier defers it.
"""

from __future__ import annotations

import json
import logging

import boto3  # noqa: F401
import pytest
import requests

import src.common.ducklake_reader_client as ir
from scripts.ops_portal.reader_transient import is_reader_unavailable
from src.common.ducklake_reader_retry import BUSY_MAX_ATTEMPTS

pytestmark = pytest.mark.unit

_GATEWAY = json.dumps({"message": "Internal server error"})
_OWN_500 = json.dumps({"ok": False, "error_type": "unmapped"})
_PAYLOAD = {"action": "named_read", "verb": "transcript_row_masked"}


class _Resp:
    def __init__(self, status_code, text="", payload=None):
        self.status_code = status_code
        self.text = text
        self._payload = payload or {}

    def json(self):
        return self._payload


def _patch(monkeypatch, responses: list, calls: list) -> None:
    monkeypatch.setenv("DUCKLAKE_READER_URL", "https://reader.example/")

    class _Creds:
        access_key = "AK"
        secret_key = "SK"  # noqa: S105 -- fake fixture  # pragma: allowlist secret
        token = None

        def get_frozen_credentials(self):
            return self

    class _Session:
        def __init__(self, profile_name=None):
            pass

        def get_credentials(self):
            return _Creds()

    from botocore.auth import SigV4Auth

    monkeypatch.setattr(boto3, "Session", _Session)
    monkeypatch.setattr(SigV4Auth, "add_auth", lambda self, req: None)
    monkeypatch.setattr("scripts.aws_profile.resolve_aws_profile", lambda *a, **k: None)
    monkeypatch.setattr(ir.time, "sleep", lambda s: calls.append(("sleep", s)))
    seq = list(responses)

    def _post(url, data=None, headers=None, timeout=None):
        calls.append(("post", url))
        item = seq.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    monkeypatch.setattr(requests, "post", _post)


def _posts(calls: list) -> int:
    return sum(1 for kind, _ in calls if kind == "post")


def test_gateway_default_500_retried_then_succeeds(monkeypatch, caplog):
    calls: list = []
    _patch(monkeypatch, [_Resp(500, _GATEWAY), _Resp(200, payload={"ok": True})], calls)
    with caplog.at_level(logging.WARNING, logger=ir.logger.name):
        assert ir.DuckLakeReader()._invoke(_PAYLOAD) == {"ok": True}
    assert _posts(calls) == 2
    assert any("reader busy" in r.getMessage() and "transcript_row_masked" in r.getMessage() for r in caplog.records)


def test_429_retried_then_succeeds(monkeypatch):
    calls: list = []
    _patch(monkeypatch, [_Resp(429, "{}"), _Resp(429, "{}"), _Resp(200, payload={"ok": True})], calls)
    assert ir.DuckLakeReader()._invoke(_PAYLOAD) == {"ok": True}
    assert _posts(calls) == 3


def test_connection_error_retried_then_succeeds(monkeypatch, caplog):
    calls: list = []
    _patch(monkeypatch, [requests.exceptions.ProxyError("dropped"), _Resp(200, payload={"ok": True})], calls)
    with caplog.at_level(logging.WARNING, logger=ir.logger.name):
        assert ir.DuckLakeReader()._invoke(_PAYLOAD) == {"ok": True}
    assert any("reader connection dropped" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("status", "text", "expect"),
    [(429, "{}", "reader busy (429)"), (500, _GATEWAY, "reader busy or gateway integration failure")],
)
def test_busy_exhausted_raises_reader_busy(monkeypatch, status, text, expect):
    calls: list = []
    _patch(monkeypatch, [_Resp(status, text)] * BUSY_MAX_ATTEMPTS, calls)
    with pytest.raises(ir.ReaderBusyError) as info:
        ir.DuckLakeReader()._invoke(_PAYLOAD)
    assert _posts(calls) == BUSY_MAX_ATTEMPTS
    assert info.value.status == status and isinstance(info.value, ir.ReaderInvokeError)
    msg = str(info.value)
    assert expect in msg and "transcript_row_masked" in msg


def test_busy_exhausted_names_api_cause(monkeypatch):
    calls: list = []
    ids = [f"00000000-0000-0000-0000-00000000000{i}" for i in range(BUSY_MAX_ATTEMPTS)]
    resps = []
    for rid in ids:
        resp = _Resp(500, _GATEWAY)
        resp.headers = {"x-amzn-RequestId": rid}
        resps.append(resp)
    _patch(monkeypatch, resps, calls)
    monkeypatch.setenv("DUCKLAKE_READER_URL", "https://abcde12345.execute-api.eu-west-2.amazonaws.com/live/ops/reader")
    seen: list = []
    monkeypatch.setattr(
        ir,
        "api_explainer",
        lambda service, region, session: lambda request_ids, started: seen.append(list(request_ids)) or "CAUSE-LINE",
    )
    with pytest.raises(ir.ReaderBusyError) as info:
        ir.DuckLakeReader()._invoke(_PAYLOAD)
    assert str(info.value).endswith("; CAUSE-LINE") and seen == [ids]


def test_ssl_error_not_retried(monkeypatch):
    calls: list = []
    _patch(monkeypatch, [requests.exceptions.SSLError("bad")], calls)
    with pytest.raises(requests.exceptions.SSLError):
        ir.DuckLakeReader()._invoke(_PAYLOAD)
    assert _posts(calls) == 1


def test_read_timeout_not_retried(monkeypatch):
    calls: list = []
    _patch(monkeypatch, [requests.exceptions.ReadTimeout("slow")], calls)
    with pytest.raises(requests.exceptions.ReadTimeout):
        ir.DuckLakeReader()._invoke(_PAYLOAD)
    assert _posts(calls) == 1


def test_connection_error_exhausted_reraises(monkeypatch):
    calls: list = []
    errs = [requests.exceptions.ConnectionError(f"d{i}") for i in range(BUSY_MAX_ATTEMPTS)]
    _patch(monkeypatch, errs, calls)
    with pytest.raises(requests.exceptions.ConnectionError) as info:
        ir.DuckLakeReader()._invoke(_PAYLOAD)
    assert info.value is errs[-1] and _posts(calls) == BUSY_MAX_ATTEMPTS
    assert is_reader_unavailable(info.value)


def test_reader_own_500_not_retried(monkeypatch):
    calls: list = []
    _patch(monkeypatch, [_Resp(500, _OWN_500)], calls)
    with pytest.raises(ir.ReaderInvokeError) as info:
        ir.DuckLakeReader()._invoke(_PAYLOAD)
    assert not isinstance(info.value, ir.ReaderBusyError) and _posts(calls) == 1
