"""rec-5913: the reader's busy classification and jittered schedule."""

from __future__ import annotations

import random

import pytest

from src.common import ducklake_reader_retry as rr

pytestmark = pytest.mark.unit

_GATEWAY = {"message": "Internal server error"}


def test_busy_classification():
    assert rr.is_busy(429, None)
    assert rr.is_busy(500, _GATEWAY)
    assert not rr.is_busy(500, {"ok": False, "error_type": "unmapped"})
    assert not rr.is_busy(500, None)
    assert not rr.is_busy(502, _GATEWAY)


def test_busy_delay_jittered_and_capped():
    rng = random.Random(7)
    for attempt in range(5):
        for _ in range(50):
            d = rr.busy_delay(attempt, rng)
            base = min(30, 2**attempt)
            assert 0.5 * base <= d <= base


class _Resp:
    def __init__(self, status_code, text="", payload=None):
        self.status_code, self.text, self._payload = status_code, text, payload or {}

    def json(self):
        return self._payload


def _run(monkeypatch, items: list):
    import json
    import logging

    sleeps: list[float] = []
    monkeypatch.setattr(rr.time, "sleep", sleeps.append)
    seq = list(items)

    def send():
        item = seq.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def parse(text):
        try:
            parsed = json.loads(text)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def fail(kind, status, text, body):
        return RuntimeError(f"{kind}:{status}")

    out = rr.post_with_retries(
        send,
        action="a",
        verb="v",
        parse_error=parse,
        fail=fail,
        log=logging.getLogger("t"),
        transient_status=frozenset({502, 503, 504}),
        transient_backoff=(2.0, 4.0),
        deadline_error_type="deadline",
    )
    return out, sleeps


def test_loop_returns_200_and_sleeps_on_each_retry_class(monkeypatch):
    import requests

    gateway = '{"message": "Internal server error"}'
    items = [requests.exceptions.ConnectionError("x"), _Resp(500, gateway), _Resp(502, "x"), _Resp(200, payload={"ok": 1})]
    out, sleeps = _run(monkeypatch, items)
    assert out == {"ok": 1} and len(sleeps) == 3 and sleeps[2] == 2.0


@pytest.mark.parametrize(
    ("resp", "kind"),
    [
        (_Resp(413, "{}"), "too_large:413"),
        (_Resp(504, '{"error_type": "deadline"}'), "deadline:504"),
        (_Resp(400, "{}"), "error:400"),
        (_Resp(500, '{"ok": false}'), "error:500"),
    ],
)
def test_loop_terminal_answers(monkeypatch, resp, kind):
    with pytest.raises(RuntimeError, match=kind):
        _run(monkeypatch, [resp])


def test_loop_busy_budget_and_non_retryable_exception(monkeypatch):
    with pytest.raises(RuntimeError, match="busy:429"):
        _run(monkeypatch, [_Resp(429, "{}")] * rr.BUSY_MAX_ATTEMPTS)
    with pytest.raises(ValueError):
        _run(monkeypatch, [ValueError("no")])


class _HeaderResp(_Resp):
    def __init__(self, status_code, text="", request_id="11111111-2222-3333-4444-555555555555"):
        super().__init__(status_code, text)
        self.headers = {"x-amzn-RequestId": request_id}


def _run_explained(monkeypatch, items: list, explain):
    import json
    import logging

    monkeypatch.setattr(rr.time, "sleep", lambda s: None)
    seq = list(items)

    def parse(text):
        try:
            parsed = json.loads(text)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def send():
        item = seq.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    return rr.post_with_retries(
        send,
        action="a",
        verb="v",
        parse_error=parse,
        fail=lambda kind, status, text, body: RuntimeError(f"{kind}:{status}"),
        log=logging.getLogger("t"),
        transient_status=frozenset({502, 503, 504}),
        transient_backoff=(2.0, 4.0),
        deadline_error_type="deadline",
        explain=explain,
    )


def test_loop_untyped_failure_names_api_cause(monkeypatch):
    calls = []
    explain = lambda ids, started: calls.append(list(ids)) or "API access log: status=500"  # noqa: E731
    gateway = '{"message": "Internal server error"}'
    with pytest.raises(RuntimeError) as info:
        _run_explained(monkeypatch, [_HeaderResp(500, gateway, f"id{i}") for i in range(rr.BUSY_MAX_ATTEMPTS)], explain)
    assert str(info.value) == "busy:500; API access log: status=500"
    assert info.value.api_cause == "API access log: status=500"
    assert calls == [[f"id{i}" for i in range(rr.BUSY_MAX_ATTEMPTS)]]


def test_loop_typed_failure_skips_lookup(monkeypatch):
    def explain(ids, started):
        raise AssertionError("no lookup for a typed or pre-answer failure")

    for resp, kind in [
        (_HeaderResp(413, "{}"), "too_large:413"),
        (_HeaderResp(504, '{"error_type": "deadline"}'), "deadline:504"),
        (_HeaderResp(500, '{"ok": false, "error_type": "unmapped"}'), "error:500"),
    ]:
        with pytest.raises(RuntimeError, match=kind) as info:
            _run_explained(monkeypatch, [resp], explain)
        assert not hasattr(info.value, "api_cause")
    import requests

    errs = [requests.exceptions.ConnectionError(f"d{i}") for i in range(rr.BUSY_MAX_ATTEMPTS)]
    with pytest.raises(requests.exceptions.ConnectionError) as info:
        _run_explained(monkeypatch, errs, explain)
    assert info.value is errs[-1]


def test_api_explainer_only_for_execute_api():
    assert rr.api_explainer("lambda", "eu-west-2", object()) is None
    assert callable(rr.api_explainer("execute-api", "eu-west-2", object()))
