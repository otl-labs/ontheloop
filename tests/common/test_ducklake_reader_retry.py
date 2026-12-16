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
