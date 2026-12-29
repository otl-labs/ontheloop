"""Masked literal search across up to seven UTC days for transcript_window_search_masked (Decision 239; rec-6276).

One statement per day, newest day first. The gate (src.sensitive_values.gate) flags every row masking could change; all of
them are masked whole and then matched, whatever the phrase, so masking work does not depend on it. A row the gate cleared is
matched in SQL, and each one served is masked too: a changed text is a gate defect and fails the call without naming anything.
The pattern is never logged and only ever reaches SQL as a bound value.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any, Callable

from src.common import ducklake_event_reads as ev
from src.common import ducklake_runtime as rt
from src.common.ducklake_content_read_verbs import (
    CONTENT_READS,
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


class GateDefectError(rt.DuckLakeRuntimeError):
    """The gate cleared a row that masking changes, or SQL matched a row whose served text lacks the phrase."""

    error_type = "gate_defect"


def run_day(con: Any, day: datetime, values: dict[str, Any]) -> list[dict[str, Any]]:
    """The window statement for the one UTC day starting at *day*, bound with exactly the names it uses."""
    sql = ev.render_sql(CONTENT_READS[VERB])
    bound = {**values, "part_from": day, "part_to": day + timedelta(days=1), "gate": superset_pattern(masked.PROFILE)}
    used = set(ev._BOUND_NAME.findall(sql))
    cursor = con.execute(sql, {name: value for name, value in bound.items() if name in used})
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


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
    values = window_search_values(ev.bind_values(entry, params), params, now())
    ev.require_production_pin()
    if not day_in_read_window(values["part_from"], now()):
        return None
    meta["days"] = (values["part_from"].date().isoformat(), (values["part_to"] - timedelta(days=1)).date().isoformat())
    run = connect()
    return serve_window_search(
        lambda day: run(lambda con: run_day(con, day, values)), values, lambda: time.perf_counter() - started
    )


def _order(row: dict[str, Any]) -> tuple[Any, ...]:
    ordinal = -1 if row["source_ordinal"] is None else row["source_ordinal"]
    return (row["event_timestamp"], ordinal, row["producer"], row["event_id"], row["parser_version"])


def _payload(row: dict[str, Any]) -> bytes:
    text = mask(row["content"], masked.PROFILE).text
    if not row["flagged"] and text != row["content"]:
        raise GateDefectError("the detector cleared a row that masking changes")
    return text.encode("utf-8")


def _session(
    rows: list[dict[str, Any]], values: dict[str, Any], needle: bytes, wanted: bool
) -> tuple[list[tuple[dict[str, Any], bytes, int]], int]:
    """(the rows to hit with their masked payload and offset, the session's count of matched rows).

    Every flagged row is masked, whether or not it will be served; a cleared row only when it will be.
    """
    chosen: list[tuple[dict[str, Any], bytes, int]] = []
    flagged_matches = 0
    for row in sorted(rows, key=_order):
        serve = wanted and len(chosen) < WINDOW_HITS_PER_SESSION
        if not (row["flagged"] or serve):
            continue
        payload = _payload(row)
        at = (payload.lower() if values["fold"] else payload).find(needle)
        if not row["flagged"] and at < 0:
            raise GateDefectError("a cleared row lacks the phrase it matched")
        if at < 0:
            continue
        flagged_matches += bool(row["flagged"])
        if serve:
            chosen.append((row, payload, at))
    return chosen, flagged_matches + int(rows[0]["clean_matches"])


def serve_window_search(
    run: Callable[[datetime], list[dict[str, Any]]], values: dict[str, Any], elapsed: Callable[[], float]
) -> tuple[list[dict[str, Any]], masked.Served]:
    """One envelope row {sessions, sessions_matched, days_searched, next_day_to, complete, truncated, ...}.

    *run* returns one day's rows. No new day starts once *elapsed* reaches DAY_BUDGET_S; next_day_to is then the newest day
    not searched. complete is true only when every day was searched, no session was left out by max_sessions, no row is held
    as a separate object and no key is conflicted.
    """
    needle = values["pattern"].encode("utf-8")
    needle = needle.lower() if values["fold"] else needle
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
        rows = run(day)
        searched += 1
        objects += int(rows[0]["unsearched_objects"])
        conflicts.extend(rows[0]["conflicted_grain_keys"])
        by_session: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if row["session_id"] is not None:
                by_session.setdefault(row["session_id"], []).append(row)
        for session_id in sorted(by_session, reverse=True):
            wanted = len(sessions) < values["max_sessions"]
            chosen, rows_matched = _session(by_session[session_id], values, needle, wanted)
            if not rows_matched:
                continue
            matched += 1
            if not wanted:
                truncated = True
                continue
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
                    "more": rows_matched - len(hits),
                }
            )
        day -= timedelta(days=1)
    envelope = {
        "sessions": sessions,
        "sessions_matched": matched,
        "days_searched": searched,
        "next_day_to": next_day_to,
        "complete": next_day_to is None and not truncated and not objects and not conflicts,
        "truncated": truncated,
        "unsearched_objects": objects,
        "conflicts": conflicts[:MAX_CONFLICTS],
        "mask_counts": counts,
        "detector": fingerprint(masked.PROFILE),
        "data_class": masked.UNTRUSTED,
    }
    return [envelope], masked.Served(served_rows, served_bytes, counts)
