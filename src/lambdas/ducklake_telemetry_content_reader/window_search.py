"""Masked literal search across up to seven UTC days for transcript_window_search_masked (Decision 239; rec-6276).

One statement per day, newest day first, its rows folded as they arrive so a day's text is never held whole. The gate
(src.sensitive_values.gate) flags every row masking could change; all of them are masked whole and then matched, whatever the
phrase, so masking work does not depend on it. A row the gate cleared is matched in SQL, and each one served is masked too: a
changed text is a gate defect and fails the call without naming anything. The pattern is never logged and only ever reaches
SQL as a bound value. A caller that names no purposes stops reading tool results once the session list is full (rec-7625).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Iterator

from src.common import ducklake_event_reads as ev
from src.common import ducklake_runtime as rt
from src.common.ducklake_content_read_verbs import (
    CONTENT_READS,
    DEFAULT_PURPOSES,
    WINDOW_HITS_PER_SESSION,
    day_in_read_window,
    window_search_values,
)
from src.lambdas.ducklake_telemetry_content_reader import masked, search
from src.sensitive_values import fingerprint, mask
from src.sensitive_values.gate import superset_pattern

VERB = "transcript_window_search_masked"
DAY_BUDGET_S = 40.0
MAX_CONFLICTS = 50
FETCH_ROWS = 64
_GRAIN_KEY = ("session_id", "producer", "event_id", "parser_version")


class GateDefectError(rt.DuckLakeRuntimeError):
    """The gate cleared a row that masking changes, or SQL matched a row whose served text lacks the phrase."""

    error_type = "gate_defect"


def run_bound(con: Any, entry: ev.EventRead, bound: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The entry's statement as a stream of rows, bound with exactly the names it uses."""
    sql = ev.render_sql(entry)
    used = set(ev._BOUND_NAME.findall(sql))
    cursor = con.execute(sql, {name: value for name, value in bound.items() if name in used})
    columns = [desc[0] for desc in cursor.description]
    while batch := cursor.fetchmany(FETCH_ROWS):
        for row in batch:
            yield dict(zip(columns, row))


def run_day(con: Any, day: datetime, values: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The window statement for the one UTC day starting at *day*, as a stream of rows."""
    bound = {**values, "part_from": day, "part_to": day + timedelta(days=1), "gate": superset_pattern(masked.PROFILE)}
    return run_bound(con, CONTENT_READS[VERB], bound)


def read_window(
    entry: ev.EventRead,
    params: Any,
    meta: dict[str, Any],
    connect: Callable[[], Callable[[Callable[[Any], Any]], Any]],
    now: Callable[[], datetime],
) -> tuple[list[dict[str, Any]], masked.Served] | None:
    """The verb's read: params and the 90-day limit are checked before *connect*; None means day_from is outside it.

    *connect* returns run(query), which runs one query on the warm connection under the deadline, one statement per day.
    """
    started = time.perf_counter()
    bound = ev.bind_values(entry, params)
    named = bound["purposes"] is not None
    values = window_search_values(bound, params, now())
    ev.require_production_pin()
    if not day_in_read_window(values["part_from"], now()):
        return None
    meta["days"] = (values["part_from"].date().isoformat(), (values["part_to"] - timedelta(days=1)).date().isoformat())
    run = connect()
    needle = _needle(values)
    return _serve(
        lambda day, purposes: run(lambda con: _fold_day(run_day(con, day, {**values, "purposes": purposes}), values, needle)),
        values,
        lambda: time.perf_counter() - started,
        skip_when_full=not named,
    )


def _order(row: dict[str, Any]) -> tuple[Any, ...]:
    ordinal = -1 if row["source_ordinal"] is None else row["source_ordinal"]
    return (row["event_timestamp"], ordinal, row["producer"], row["event_id"], row["parser_version"])


def _payload(row: dict[str, Any]) -> bytes:
    text = mask(row["content"], masked.PROFILE).text
    if not row["flagged"] and text != row["content"]:
        raise GateDefectError("the detector cleared a row that masking changes")
    return text.encode("utf-8")


def _needle(values: dict[str, Any]) -> bytes:
    needle = values["pattern"].encode("utf-8")
    return needle.lower() if values["fold"] else needle


def _find(payload: bytes, values: dict[str, Any], needle: bytes) -> int:
    return (payload.lower() if values["fold"] else payload).find(needle)


@dataclass
class _Session:
    """A session's matched rows in one day: how many, and the first WINDOW_HITS_PER_SESSION of them in _order."""

    matched: int = 0
    first: list[tuple[tuple[Any, ...], dict[str, Any], bytes | None, int]] = field(default_factory=list)


@dataclass
class _Day:
    unsearched_objects: int = 0
    conflicted_grain_keys: list[dict[str, Any]] = field(default_factory=list)
    sessions: dict[str, _Session] = field(default_factory=dict)


def _fold_day(rows: Iterable[dict[str, Any]], values: dict[str, Any], needle: bytes) -> _Day:
    """One day's stream folded as it arrives, keeping no text beyond each session's first matching rows.

    Every flagged row is masked here, whether or not it will be served, and counts only if its masked text matches; a cleared
    row matched in SQL counts as it is and is masked only when served.
    """
    day = _Day()
    seen: set[tuple[Any, ...]] = set()
    for row in rows:
        day.unsearched_objects = int(row["unsearched_objects"])
        day.conflicted_grain_keys = row["conflicted_grain_keys"]
        key = tuple(row[c] for c in _GRAIN_KEY)
        if row["session_id"] is None or key in seen:
            continue
        seen.add(key)
        payload, at = None, -1
        if row["flagged"]:
            payload = _payload(row)
            at = _find(payload, values, needle)
            if at < 0:
                continue
            row = {**row, "content": None}
        state = day.sessions.setdefault(row["session_id"], _Session())
        state.matched += 1
        state.first = sorted([*state.first, (_order(row), row, payload, at)], key=lambda c: c[0])[:WINDOW_HITS_PER_SESSION]
    return day


def _chosen(state: _Session, values: dict[str, Any], needle: bytes) -> list[tuple[dict[str, Any], bytes, int]]:
    """(row, masked payload, offset) for each row the session serves."""
    out = []
    for _, row, payload, at in state.first:
        if payload is None:
            payload = _payload(row)
            at = _find(payload, values, needle)
            if at < 0:
                raise GateDefectError("a cleared row lacks the phrase it matched")
        out.append((row, payload, at))
    return out


def serve_window_search(
    run: Callable[[datetime], Iterable[dict[str, Any]]], values: dict[str, Any], elapsed: Callable[[], float]
) -> tuple[list[dict[str, Any]], masked.Served]:
    """One envelope row {sessions, sessions_matched, days_searched, next_day_to, complete, truncated, ...}.

    *run* returns one day's rows; see _serve. The purposes in *values* count as named, so no day goes without tool results.
    """
    needle = _needle(values)
    return _serve(lambda day, _: _fold_day(run(day), values, needle), values, elapsed)


def _serve(
    fold: Callable[[datetime, list[str]], _Day],
    values: dict[str, Any],
    elapsed: Callable[[], float],
    skip_when_full: bool = False,
) -> tuple[list[dict[str, Any]], masked.Served]:
    """The envelope over the days, newest first.

    *fold* returns one day folded over the given purposes. With *skip_when_full*, a day that starts after the session list
    holds max_sessions is read without tool_result. No new day starts once *elapsed* reaches DAY_BUDGET_S; next_day_to is
    then the newest day not searched. complete is true only when every day was searched with every asked purpose, no session
    was left out by max_sessions, no row is held as a separate object and no key is conflicted.
    """
    needle = _needle(values)
    every = values.get("purposes") or list(DEFAULT_PURPOSES)
    without_results = [p for p in DEFAULT_PURPOSES if p != "tool_result"]
    skipped = 0
    day = values["part_to"] - timedelta(days=1)
    sessions: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    matched = searched = objects = served_rows = served_bytes = 0
    next_day_to: str | None = None
    truncated = False
    while day >= values["part_from"]:
        if searched and elapsed() >= DAY_BUDGET_S:
            next_day_to = day.date().isoformat()
            break
        full = skip_when_full and len(sessions) >= values["max_sessions"]
        skipped += full
        folded = fold(day, without_results if full else every)
        searched += 1
        objects += folded.unsearched_objects
        conflicts.extend(folded.conflicted_grain_keys)
        for session_id in sorted(folded.sessions, reverse=True):
            matched += 1
            if len(sessions) >= values["max_sessions"]:
                truncated = True
                continue
            state = folded.sessions[session_id]
            chosen = _chosen(state, values, needle)
            hits = []
            for row, payload, offset in chosen:
                snippet, snippet_counts = search._snippet(payload, offset, len(needle), values["snippet_bytes"])
                served_rows += 1
                served_bytes += len(snippet.encode("utf-8"))
                masked._add(counts, snippet_counts)
                hits.append(
                    {
                        "event_id": row["event_id"],
                        "parser_version": row["parser_version"],
                        "event_timestamp": row["event_timestamp"].isoformat(),
                        "purpose": row["purpose"],
                        "offset": offset,
                        "masked_sha256": masked._sha256(payload),
                        "snippet": snippet,
                    }
                )
            sessions.append(
                {
                    "session_id": session_id,
                    "producer": chosen[0][0]["producer"],
                    "hits": hits,
                    "more": state.matched - len(hits),
                }
            )
        day -= timedelta(days=1)
    envelope = {
        "sessions": sessions,
        "sessions_matched": matched,
        "days_searched": searched,
        "next_day_to": next_day_to,
        "complete": next_day_to is None and not truncated and not objects and not conflicts and not skipped,
        "truncated": truncated,
        "tool_results_skipped_days": skipped,
        "unsearched_objects": objects,
        "conflicts": conflicts[:MAX_CONFLICTS],
        "mask_counts": counts,
        "detector": fingerprint(masked.PROFILE),
        "data_class": masked.UNTRUSTED,
    }
    return [envelope], masked.Served(served_rows, served_bytes, counts)
