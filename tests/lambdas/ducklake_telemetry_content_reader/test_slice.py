"""Mirror tests for slice.py: the whole payload is masked before any cap; caps never split a marker or a character."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

import pytest

from src.lambdas.ducklake_telemetry_content_reader import masked
from src.lambdas.ducklake_telemetry_content_reader import slice as sl
from src.sensitive_values import mask

pytestmark = pytest.mark.unit

_SID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_VALUES = {"max_row_bytes": 4096, "max_bytes": 32768}


def _row(step: int, text: str, event_id: str = "E1") -> dict[str, Any]:
    return {
        "session_id": _SID,
        "producer": "claude_code",
        "event_id": event_id,
        "parser_version": 3,
        "event_timestamp": datetime(2026, 12, 1, tzinfo=timezone.utc),
        "purpose": "response",
        "origin": "assistant",
        "content": text,
        "content_uri": None,
        "content_sha256": "0" * 64,
        "content_bytes": len(text.encode("utf-8")),
        "content_omitted_reason": None,
        "step": step,
        "total_steps": 9,
        "conflicted_grain_keys": [],
    }


def _serve(rows: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    (envelope,), _ = sl.serve_slice(rows, {**_VALUES, **over}, None)
    return envelope


def test_mask_runs_before_the_cap() -> None:
    key = "".join(["AKIA", "ABCDEFGHIJKLMNOP"])
    text = "x" * 3000 + f" key={key} " + "y" * 3000
    whole = mask(text, masked.PROFILE).text.encode("utf-8")
    (row,) = _serve([_row(1, text)], max_row_bytes=1000)["rows"]
    assert key not in row["text"] and row["elided_bytes"] > 0
    assert row["masked_bytes"] == len(whole) and row["masked_sha256"] == hashlib.sha256(whole).hexdigest()
    assert len(row["text"].encode("utf-8")) <= 1000


def test_cap_never_splits_a_redaction_marker_or_utf8() -> None:
    marker = "[REDACTED:ACCOUNT_ID]"
    failures = []
    for width in range(20, 60):
        text = ("e" * width) + marker + ("\u65e5" * width) + marker + ("z" * width)
        for cap in range(150, 240, 7):
            (row,) = _serve([_row(1, text)], max_row_bytes=cap, max_bytes=cap)["rows"]
            body = re.sub(r"\[elided[^\]]*\]", "", row["text"]).replace(marker, "")
            if "REDACTED" in body or "ACCOUNT_ID" in body or "\ufffd" in body or "[" in body or "]" in body:
                failures.append((width, cap))
    assert not failures


def test_budget_stops_with_next_from_step() -> None:
    rows = [_row(i, "a" * 100, f"E{i}") for i in (1, 2, 3, 4)]
    envelope = _serve(rows, max_bytes=250)
    assert [r["step"] for r in envelope["rows"]] == [1, 2] and envelope["truncated"] is True
    assert (envelope["next_from_step"], envelope["first_step"], envelope["last_step"]) == (3, 1, 2)
    assert envelope["partial_step"] is None
    assert envelope["served_bytes"] <= 250
    one = _serve([_row(5, "b" * 500)], max_bytes=100)
    assert len(one["rows"]) == 1 and one["served_bytes"] <= 100
    slow = sl.serve_slice(rows, _VALUES, lambda: 1.0)[0][0]
    assert len(slow["rows"]) == 1 and slow["next_from_step"] == 2 and slow["partial_step"] is None
    empty = _serve([{**_row(0, ""), "event_id": None}])
    assert empty["rows"] == [] and empty["total_steps"] == 9 and (empty["first_step"], empty["last_step"]) == (0, 0)


def test_elided_row_carries_the_whole_payload_hash() -> None:
    text = "".join(f"line {i}\n" for i in range(2000))
    (row,) = _serve([_row(2, text)], max_row_bytes=500)["rows"]
    payload = text.encode("utf-8")
    assert row["elided_bytes"] == len(payload) - sum(
        len(p.encode()) for p in (row["text"].split("\n[elided")[0], row["text"].split("]\n", 1)[1])
    )
    assert row["masked_bytes"] == len(payload) and row["masked_sha256"] == hashlib.sha256(payload).hexdigest()
    assert f"of {len(payload)}; read the rest with transcript_row_masked offset " in row["text"]
    whole = _serve([_row(2, "small")])["rows"][0]
    assert whole["elided_bytes"] == 0 and whole["text"] == "small"


def test_omitted_row_has_no_text_and_keeps_its_reason() -> None:
    row = {**_row(1, ""), "content": None, "content_uri": None, "content_omitted_reason": "too_large"}
    (served,) = _serve([row])["rows"]
    assert served["text"] is None and served["omitted_reason"] == "too_large" and served["masked_sha256"] is None


def test_a_stop_inside_a_served_step_resumes_at_the_next_step() -> None:
    rows = [_row(1, "a" * 100, "E1"), _row(1, "b" * 100, "E2"), _row(2, "c" * 100, "E3")]
    envelope = _serve(rows, max_bytes=150)
    assert [r["event_id"] for r in envelope["rows"]] == ["E1"] and envelope["truncated"] is True
    assert (envelope["next_from_step"], envelope["partial_step"]) == (2, 1)
    resumed = _serve(rows[2:], max_bytes=150)
    assert [r["event_id"] for r in resumed["rows"]] == ["E3"] and resumed["truncated"] is False
