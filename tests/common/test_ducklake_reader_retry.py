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
