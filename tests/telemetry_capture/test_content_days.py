"""search-days follows next_day_to, repeats a typed 504 at most twice and combines its machine line (rec-6276)."""

from __future__ import annotations

import argparse
import io
from typing import Any

import pytest

from scripts.telemetry_capture import content_days
from src.common.ducklake_reader_client import ReaderInvokeError

pytestmark = pytest.mark.unit


def _envelope(sessions: list[str], next_day_to: str | None, **over: Any) -> dict[str, Any]:
    hit = {"purpose": "response", "event_id": "E1", "parser_version": 1, "offset": 3, "snippet": "a needle"}
    return {
        "sessions": [{"session_id": s, "producer": "claude_code", "more": 0, "hits": [hit]} for s in sessions],
        "sessions_matched": len(sessions),
        "days_searched": 2,
        "next_day_to": next_day_to,
        "truncated": False,
        "unsearched_objects": 0,
        "conflicts": [],
        "mask_counts": {},
        "detector": "d",
        **over,
    }


class Reader:
    def __init__(self, *answers: Any) -> None:
        self.answers, self.calls = list(answers), []

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        self.calls.append((verb, params))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return [answer]


def _run(reader: Reader, *argv: str) -> str:
    parser = argparse.ArgumentParser()
    content_days.add_flags(parser)
    out, framed = io.StringIO(), []
    args = parser.parse_args(["--from", "2026-12-18", "--to", "2026-12-21", *argv, "--", "-needle"])
    content_days.run_search_days(args, reader, out, lambda lines, nonce, header, o: framed.append(lines))
    return "\n".join(line for lines in framed for line in lines) + "\n" + out.getvalue()


def _fault(status: int, error_type: str) -> ReaderInvokeError:
    return ReaderInvokeError("named_read", status, "failed", {"error_type": error_type})


def test_search_days_follows_the_next_day_and_retries_a_typed_504_twice() -> None:
    slow = _fault(504, content_days.DEADLINE_ERROR_TYPE)
    conflict = {"producer": "p", "event_id": "E", "parser_version": 1}
    reader = Reader(
        _envelope(["S1"], "2026-12-19", conflicts=[conflict]),
        slow,
        slow,
        _envelope(["S2"], None, unsearched_objects=1, conflicts=[conflict]),
    )
    out = _run(reader, "--purposes", "response,prompt", "--ignore-case")
    assert [p["day_to"] for _, p in reader.calls] == ["2026-12-21", "2026-12-19", "2026-12-19", "2026-12-19"]
    assert reader.calls[0] == (
        content_days.VERB,
        {
            "day_from": "2026-12-18",
            "day_to": "2026-12-21",
            "pattern": "-needle",
            "case_insensitive": True,
            "purposes": ["response", "prompt"],
        },
    )
    assert "[session S1 producer=claude_code more=0]" in out and "[hit purpose=response event_id=E1" in out
    assert out.splitlines()[-1] == (
        "complete=false truncated=false sessions=2 sessions_matched=2 days_searched=4 unsearched_objects=1 conflicts=1 "
        "tool_results_skipped_days=0 content_calls=4"
    )
    with pytest.raises(ReaderInvokeError):
        _run(Reader(slow, slow, slow), "--producers", "litellm", "--max-sessions", "3")
    for other in (_fault(504, "gateway"), _fault(500, content_days.DEADLINE_ERROR_TYPE)):
        reader = Reader(other)
        with pytest.raises(ReaderInvokeError):
            _run(reader)
        assert len(reader.calls) == 1
    stopped = _run(Reader(_envelope([], "2026-12-19"), _envelope([], "2026-12-18")), "--max-calls", "2")
    assert "complete=false" in stopped and "content_calls=2" in stopped
    assert "complete=true" in _run(Reader(_envelope(["S1"], None)))


def test_search_days_reports_days_without_tool_results() -> None:
    reader = Reader(
        _envelope(["S1"], "2026-12-19", tool_results_skipped_days=2),
        _envelope(["S2"], None, tool_results_skipped_days=1),
    )
    out = _run(reader)
    assert "complete=false" in out and "tool_results_skipped_days=3 content_calls=2" in out
    assert "tool_results_skipped_days=0 content_calls=1" in _run(Reader(_envelope(["S1"], None)))
