"""rec-5913: a reader error names the failing verb, and a busy page is retried inside fetch_row.

HEAVY-DEP MARKER MODULE: the SigV4 path needs boto3/requests/botocore, so the module-level boto3 import makes
--collect-only fail where they are absent and the fast tier defers it.
"""

from __future__ import annotations

import base64
import hashlib
import json

import boto3  # noqa: F401
import pytest
import requests

import src.common.ducklake_reader_client as ir
from scripts import telemetry_content as cli
from scripts.telemetry_capture import read_route

pytestmark = pytest.mark.unit

_TEXT = "masked transcript text"


class _Resp:
    def __init__(self, status_code, text="", payload=None):
        self.status_code = status_code
        self.text = text
        self._payload = payload or {}

    def json(self):
        return self._payload


def _page() -> dict:
    return {
        "rows": [
            {
                "storage": "inline",
                "data": base64.b64encode(_TEXT.encode()).decode(),
                "length": len(_TEXT),
                "masked_bytes": len(_TEXT),
                "masked_sha256": hashlib.sha256(_TEXT.encode()).hexdigest(),
            }
        ]
    }


def _reader(monkeypatch, responses: list) -> read_route.ContentReader:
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
    monkeypatch.setattr(ir.time, "sleep", lambda s: None)
    monkeypatch.setattr(read_route, "api_transport", lambda *a, **k: True)
    monkeypatch.setattr(read_route, "api_route_url", lambda *a, **k: "https://reader.example/")
    seq = list(responses)
    monkeypatch.setattr(requests, "post", lambda *a, **k: seq.pop(0))
    return read_route.ContentReader()


def test_a_reader_500_names_the_failing_verb(monkeypatch):
    reader = _reader(monkeypatch, [_Resp(500, json.dumps({"ok": False, "error_type": "unmapped"}))])
    with pytest.raises(ir.ReaderInvokeError) as info:
        cli.fetch_row(reader, "SID", "litellm", "E1", 1)
    assert "transcript_row_masked" in str(info.value)


def test_a_busy_page_is_retried_inside_fetch_row(monkeypatch):
    gateway = json.dumps({"message": "Internal server error"})
    reader = _reader(monkeypatch, [_Resp(500, gateway), _Resp(200, payload=_page())])
    text, _env = cli.fetch_row(reader, "SID", "litellm", "E1", 1)
    assert text == _TEXT
