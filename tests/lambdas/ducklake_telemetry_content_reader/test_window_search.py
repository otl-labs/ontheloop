"""transcript_window_search_masked serving (no duckdb): masking work, the gate defect, budgets, caps and handler edges."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import src.lambdas.ducklake_telemetry_content_reader.handler as h
from src.common import ducklake_event_reads as ev
from src.common import ducklake_runtime as rt
from src.common.ducklake_content_read_verbs import CONTENT_READS, DEFAULT_PURPOSES
from src.lambdas.ducklake_telemetry_content_reader import window_search
from src.sensitive_values import mask

pytestmark = pytest.mark.unit

_TOKEN = "ghp_" + "w" * 40
_VERB = "transcript_window_search_masked"
_SIDS = tuple(f"01ARZ3NDEKTSV4RRFFQ69G5F{n:02d}" for n in range(9))


def _row(
    text: str | None, session_id: str | None = _SIDS[1], at: int = 0, flagged: bool = False, **over: Any
) -> dict[str, Any]:
    return {
        "unsearched_objects": 0,
        "conflicted_grain_keys": [],
        "session_id": session_id,
        "producer": "claude_code",
        "event_id": f"E{at}",
        "parser_version": 1,
        "event_timestamp": datetime(2026, 12, 20, 0, 0, at, tzinfo=timezone.utc),
        "source_ordinal": at,
        "purpose": "response",
        "flagged": flagged,
        "content": text,
        **over,
    }


def _values(pattern: str = "needle", days: int = 1, **over: Any) -> dict[str, Any]:
    first = datetime(2026, 12, 20, tzinfo=timezone.utc)
    return {
        "pattern": pattern,
        "fold": False,
        "max_sessions": 50,
        "snippet_bytes": 100,
        "part_from": first,
        "part_to": first + timedelta(days=days),
        **over,
    }


def _serve(rows: list[dict[str, Any]], values: dict[str, Any], elapsed: Any = lambda: 0.0) -> dict[str, Any]:
    (envelope,), _ = window_search.serve_window_search(lambda day: rows, values, elapsed)
    return envelope


def _counted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    def counting(text: str, profile: str) -> Any:
        seen.append(text)
        return mask(text, profile)

    monkeypatch.setattr(window_search, "mask", counting)
    return seen


def test_mask_calls_are_the_same_for_a_planted_secret_and_a_random_phrase(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_row(f"use {_TOKEN}", at=0, flagged=True), _row(f"again {_TOKEN}", _SIDS[2], 1, flagged=True)]
    seen = _counted(monkeypatch)
    outcomes = []
    for phrase, max_sessions in ((_TOKEN[:20], 50), ("zq9zq9zq9", 50), (_TOKEN[:20], 1), ("zq9zq9zq9", 1)):
        del seen[:]
        envelope = _serve(rows, _values(phrase, max_sessions=max_sessions))
        outcomes.append(sorted(seen))
        assert envelope["sessions"] == [] and envelope["sessions_matched"] == 0 and envelope["complete"] is True
    assert outcomes == [sorted(r["content"] for r in rows)] * 4


def test_changed_unflagged_row_fails_the_call_closed() -> None:
    for text in (f"needle {_TOKEN}", "no phrase here"):
        with pytest.raises(window_search.GateDefectError) as refused:
            _serve([_row(text)], _values())
        assert _TOKEN not in str(refused.value) and "needle " not in str(refused.value)


def test_the_day_is_fetched_in_batches_and_folded_as_it_arrives(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [_row(f"needle {_TOKEN}", at=0, flagged=True)] + [
        _row(f"needle {n}", at=n % 60, event_id=f"E{n}") for n in range(1, 200)
    ]
    names = list(_row(None))
    events: list[str] = []

    class Cursor:
        description = [(n,) for n in names]
        left = [tuple(r[n] for n in names) for r in rows]

        def fetchall(self) -> list[tuple[Any, ...]]:
            raise AssertionError("the day must not be fetched whole")

        def fetchmany(self, size: int) -> list[tuple[Any, ...]]:
            events.append("fetch")
            batch, self.left = self.left[:size], self.left[size:]
            return batch

    class Con:
        def execute(self, sql: str, params: Any = None) -> Cursor:
            return Cursor()

    def run(query: Any) -> Any:
        events.append("enter")
        out = query(Con())
        events.append("leave")
        return out

    def counting(text: str, profile: str) -> Any:
        events.append("mask")
        return mask(text, profile)

    monkeypatch.setattr(window_search, "mask", counting)
    day = _day(1)
    result = window_search.read_window(
        CONTENT_READS[_VERB],
        {"day_from": day, "day_to": day, "pattern": "needle"},
        {},
        lambda: run,
        lambda: datetime.now(timezone.utc),
    )
    assert result is not None
    ((envelope,), _) = result
    assert envelope["sessions"][0]["more"] == 197
    assert events.count("fetch") > 2
    last_fetch = len(events) - 1 - events[::-1].index("fetch")
    assert events.index("enter") < events.index("mask") < last_fetch < events.index("leave")


def test_day_budget_stops_before_a_new_day_and_names_the_next() -> None:
    days: list[str] = []

    def run(day: datetime) -> list[dict[str, Any]]:
        days.append(day.date().isoformat())
        return [_row(None, session_id=None)]

    (envelope,), _ = window_search.serve_window_search(run, _values(days=3), lambda: window_search.DAY_BUDGET_S)
    assert days == ["2026-12-22"] and envelope["days_searched"] == 1
    assert envelope["next_day_to"] == "2026-12-21" and envelope["complete"] is False and envelope["truncated"] is False
    del days[:]
    (envelope,), _ = window_search.serve_window_search(run, _values(days=3), lambda: 0.0)
    assert days == ["2026-12-22", "2026-12-21", "2026-12-20"]
    assert envelope["next_day_to"] is None and envelope["complete"] is True and envelope["days_searched"] == 3


def test_three_hits_per_session_and_max_sessions_truncate() -> None:
    rows = [_row(f"needle {n}", at=n) for n in (2, 0, 1, 3, 5)]
    rows += [_row(f"needle {_TOKEN}", at=4, flagged=True)]
    rows += [_row("needle", _SIDS[2], 6), _row("needle", _SIDS[3], 7)]
    envelope = _serve(rows, _values())
    assert [s["session_id"] for s in envelope["sessions"]] == [_SIDS[3], _SIDS[2], _SIDS[1]]
    last = envelope["sessions"][-1]
    assert [x["event_id"] for x in last["hits"]] == ["E0", "E1", "E2"] and last["more"] == 3
    assert envelope["truncated"] is False and envelope["complete"] is True
    capped = _serve(rows, _values(max_sessions=2))
    assert [s["session_id"] for s in capped["sessions"]] == [_SIDS[3], _SIDS[2]]
    assert capped["sessions_matched"] == 3 and capped["truncated"] is True and capped["complete"] is False


def test_skipped_object_rows_make_the_answer_incomplete() -> None:
    envelope = _serve([_row(None, session_id=None, unsearched_objects=2)], _values())
    assert envelope["unsearched_objects"] == 2 and envelope["complete"] is False and envelope["sessions"] == []


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    rt.reset_warm_connection()
    ev._INTERRUPTED_SLOTS.clear()
    state: dict[str, Any] = {"rows": [], "opened": 0, "bound": []}
    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", rt.TELEMETRY_PROD_DATA_PATH)
    monkeypatch.setenv("TELEMETRY_DSN_PARAMETER", "reader-secret")

    class Con:
        description: list[tuple[str]] = []
        result: list[tuple[Any, ...]] = []

        def execute(self, sql: str, params: Any = None) -> Con:
            if sql.lstrip().startswith("WITH"):
                state["bound"].append(params)
                names = list(_row(None))
                self.description = [(n,) for n in names]
                self.result = [tuple(r[n] for n in names) for r in state["rows"]]
            else:
                self.description, self.result = [("x",)], [(1,)]
            return self

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self.result

        def fetchmany(self, size: int) -> list[tuple[Any, ...]]:
            batch, self.result = self.result[:size], self.result[size:]
            return batch

        def close(self) -> None:
            pass

    def open_connection(**_: Any) -> Con:
        state["opened"] += 1
        return Con()

    monkeypatch.setattr(rt, "open_connection", open_connection)
    monkeypatch.setattr(rt, "fetch_dsn", lambda *a, **k: {})
    yield state
    rt.reset_warm_connection()


def _call(**params: Any) -> tuple[int, dict[str, Any]]:
    account = "".join(["1234", "5678", "9012"])
    arn = f"arn:aws:sts::{account}:assumed-role/PlatformDev/someone"
    event = {
        "body": json.dumps({"action": "named_read", "verb": _VERB, "params": params}),
        "requestContext": {"authorizer": {"iam": {"accountId": account, "userArn": arn}}},
    }
    response = h.handler(event, None)
    return response["statusCode"], json.loads(response["body"])


def _day(ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=ago)).date().isoformat()


def _lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in capsys.readouterr().out.splitlines() if '"telemetry_content_read"' in ln]


def test_response_and_log_carry_no_pre_mask_signal_phrase_or_raw_hash(
    wired: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    hit = _row(f"a needlephrase {_TOKEN}", at=0, flagged=True)
    other = _row("flagged and unmatched " + _TOKEN, _SIDS[2], 1, flagged=True)
    answers = []
    for rows in ([hit], [hit, other]):
        wired["rows"] = rows
        status, body = _call(day_from=_day(1), day_to=_day(1), pattern="needlephrase")
        assert status == 200
        (line,) = _lines(capsys)
        answers.append((body, {k: v for k, v in line.items() if k != "request_id"}))
    assert answers[0] == answers[1]
    body, line = answers[0]
    text = json.dumps(body)
    for name in ("content_sha256", "flagged", "clean_matches", "content_uri", _TOKEN):
        assert name not in text.replace("masked_sha256", "") and name not in json.dumps(line)
    assert "needlephrase" not in json.dumps(line) and line["session_id"] is None
    assert (line["day_from"], line["day_to"], line["rows"]) == (_day(1), _day(1), 1)
    assert line["mask_counts"] == {"GITHUB_TOKEN": 1} and line["masked_bytes"] > 0
    assert wired["bound"][0]["phrase"] == "needlephrase" and "needlephrase" not in wired["bound"][0]["gate"]
    wired["rows"] = [_row(f"needlephrase {_TOKEN}")]
    status, body = _call(day_from=_day(1), day_to=_day(1), pattern="needlephrase")
    assert (status, body) == (500, {"ok": False, "error_type": "gate_defect"})


def test_window_param_errors_are_400_without_echo(wired: dict[str, Any]) -> None:
    good = {"day_from": _day(2), "day_to": _day(1), "pattern": "needle"}
    cases = [
        ("day_from", "not-a-day-zzz"),
        ("day_to", _day(-2)),
        ("day_to", _day(3)),
        ("pattern", "zq"),
        ("case_insensitive", "yes-zzz"),
        ("purposes", ["zzz-purpose"]),
        ("producers", []),
        ("producers", ["zzz", "zzz"]),
        ("producers", [f"zzz{n}" for n in range(11)]),
        ("producers", ["zzz\x00"]),
        ("max_sessions", 0),
        ("max_sessions", 201),
        ("snippet_bytes", 1001),
        ("session_id", _SIDS[1]),
    ]
    for name, value in cases:
        status, body = _call(**{**good, name: value})
        assert status == 400 and body["error_type"] == "named_read_input" and body["verb"] == _VERB, (name, value)
        assert "zzz" not in body["error"] and (name in body["error"] or name == "session_id"), (name, body["error"])
    status, body = _call(**{**good, "day_from": _day(9)})  # eight days: the span is refused on day_to
    assert status == 400 and "'day_to'" in body["error"]
    assert wired["opened"] == 0


def test_day_outside_the_read_window_is_404_before_any_connection(wired: dict[str, Any]) -> None:
    status, body = _call(day_from=_day(91), day_to=_day(90), pattern="needle")
    assert (status, body["error_type"]) == (404, "outside_read_window") and wired["opened"] == 0
    wired["rows"] = [_row(None, session_id=None)]
    status, body = _call(day_from=_day(89), day_to=_day(83), pattern="needle")
    assert status == 200 and wired["opened"] == 1 and body["rows"][0]["days_searched"] == 7
    assert len(wired["bound"]) == 7


_EVERY = list(DEFAULT_PURPOSES)
_NO_RESULTS = [p for p in DEFAULT_PURPOSES if p != "tool_result"]


def _window(monkeypatch: pytest.MonkeyPatch, rows_for: Any, **params: Any) -> tuple[dict[str, Any], list[list[str]]]:
    """read_window over three days; rows_for(days ago) gives a day's rows. Returns the envelope and each day's purposes."""
    asked: list[list[str]] = []
    newest = datetime.now(timezone.utc).date() - timedelta(days=1)

    def run_day(con: Any, day: datetime, values: dict[str, Any]) -> list[dict[str, Any]]:
        asked.append(values["purposes"])
        return rows_for((newest - day.date()).days)

    monkeypatch.setattr(window_search, "run_day", run_day)
    monkeypatch.setattr(ev, "require_production_pin", lambda: None)
    result = window_search.read_window(
        CONTENT_READS[_VERB],
        {"day_from": _day(3), "day_to": _day(1), "pattern": "needle", **params},
        {},
        lambda: lambda query: query(None),
        lambda: datetime.now(timezone.utc),
    )
    assert result is not None
    ((envelope,), _) = result
    return envelope, asked


def _one_session_on_the_newest_day(ago: int) -> list[dict[str, Any]]:
    return [_row("needle")] if ago == 0 else [_row(None, session_id=None)]


def test_a_default_search_skips_tool_results_once_the_session_list_is_full(monkeypatch: pytest.MonkeyPatch) -> None:
    envelope, asked = _window(monkeypatch, _one_session_on_the_newest_day, max_sessions=1)
    assert asked == [_EVERY, _NO_RESULTS, _NO_RESULTS] and envelope["tool_results_skipped_days"] == 2
    envelope, asked = _window(monkeypatch, lambda ago: [_row("needle", _SIDS[ago])], max_sessions=2)
    assert asked == [_EVERY, _EVERY, _NO_RESULTS] and envelope["tool_results_skipped_days"] == 1
    assert envelope["sessions_matched"] == 3 and envelope["truncated"] is True


def test_a_search_that_names_purposes_reads_them_on_every_day(monkeypatch: pytest.MonkeyPatch) -> None:
    for named in (["response", "tool_result"], _EVERY):
        envelope, asked = _window(monkeypatch, _one_session_on_the_newest_day, max_sessions=1, purposes=named)
        assert asked == [named] * 3
        assert envelope["tool_results_skipped_days"] == 0 and envelope["complete"] is True


def test_a_skipped_day_makes_the_answer_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    envelope, _ = _window(monkeypatch, _one_session_on_the_newest_day, max_sessions=1)
    assert envelope["truncated"] is False and envelope["next_day_to"] is None and envelope["unsearched_objects"] == 0
    assert envelope["tool_results_skipped_days"] == 2 and envelope["complete"] is False


def test_a_default_search_with_room_answers_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    default, asked = _window(monkeypatch, _one_session_on_the_newest_day)
    named, _ = _window(monkeypatch, _one_session_on_the_newest_day, purposes=_EVERY)
    assert asked == [_EVERY] * 3 and default == named
    assert default["tool_results_skipped_days"] == 0 and default["complete"] is True


def test_read_window_binds_one_statement_per_day_with_that_days_purposes(wired: dict[str, Any]) -> None:
    wired["rows"] = [_row("needle")]
    status, body = _call(day_from=_day(3), day_to=_day(1), pattern="needle", max_sessions=1)
    assert status == 200 and body["rows"][0]["tool_results_skipped_days"] == 2
    assert [b["purposes"] for b in wired["bound"]] == [_EVERY, _NO_RESULTS, _NO_RESULTS]
