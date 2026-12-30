"""The last rows many sessions' agents wrote, for transcript_last_rows_masked (Decision 239).

One statement reads the asked sessions' day once, so 50 final answers cost about one scan instead of 50. Every row is masked
whole before any cap, as transcript_slice_masked does. A session is served whole or listed in unserved, never in part.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, Iterable

from src.common import ducklake_event_reads as ev
from src.common.ducklake_content_read_verbs import (
    LAST_ROWS_DEFAULT,
    LAST_ROWS_MAX,
    LAST_ROWS_SESSIONS_MAX,
    day_in_read_window,
)
from src.lambdas.ducklake_telemetry_content_reader import masked, window_search
from src.lambdas.ducklake_telemetry_content_reader import slice as slicing
from src.sensitive_values import fingerprint
from src.telemetry.identity import decode_time_prefix

VERB = "transcript_last_rows_masked"
SESSION_TEXT_BYTES = 2_000_000


def last_rows_values(entry: ev.EventRead, params: Any) -> dict[str, Any]:
    """The bound values: the asked sessions, their one UTC day and the rows wanted. A refusal names the parameter only."""
    values = ev.bind_values(entry, params)
    ids = params["session_ids"]
    if not isinstance(ids, list) or not 0 < len(ids) <= LAST_ROWS_SESSIONS_MAX:
        raise ev.EventReadInputError(VERB, "session_ids", f"must be a list of 1 to {LAST_ROWS_SESSIONS_MAX} session ids")
    ids = [ev._ulid(entry, "session_ids", value) for value in ids]
    days = {decode_time_prefix(value).date() for value in ids}
    if len(set(ids)) != len(ids) or len(days) != 1:
        raise ev.EventReadInputError(VERB, "session_ids", "must be unique ids of sessions filed under one UTC day")
    wanted = LAST_ROWS_DEFAULT if values["last_rows"] is None else values["last_rows"]
    if not 1 <= wanted <= LAST_ROWS_MAX:
        raise ev.EventReadInputError(VERB, "last_rows", f"must be from 1 to {LAST_ROWS_MAX}")
    start = ev._midnight(days.pop())
    return {"session_ids": ids, "last_rows": wanted, "part_from": start, "part_to": start + timedelta(days=1)}


def read_sessions(
    entry: ev.EventRead,
    params: Any,
    meta: dict[str, Any],
    connect: Callable[[], Callable[[Callable[[Any], Any]], Any]],
    now: Callable[[], datetime],
    remaining_ms: Callable[[], float] | None,
) -> tuple[list[dict[str, Any]], masked.Served] | None:
    """The verb's read: params and the 90-day limit are checked before *connect*; None means the day is outside it."""
    values = last_rows_values(entry, params)
    ev.require_production_pin()
    meta["session_ids"] = values["session_ids"]
    if not day_in_read_window(values["part_from"], now()):
        return None
    rows = connect()(lambda con: list(window_search.run_bound(con, entry, values)))
    return serve_last_rows(rows, values, remaining_ms)


def serve_last_rows(
    rows: Iterable[dict[str, Any]], values: dict[str, Any], remaining_ms: Callable[[], float] | None
) -> tuple[list[dict[str, Any]], masked.Served]:
    """One envelope row {sessions [{session_id, rows, conflicts}], not_found, unserved, served_bytes, detector, data_class}.

    Sessions come in the asked order. A session whose response cost would pass masked.SESSION_BUDGET_BYTES, or that is
    reached with less than masked.MIN_REMAINING_MS left, is listed in unserved with every later one; the first is always
    served. An id with no stored transcript row is in not_found; a stored session whose agent wrote nothing has rows [].
    """
    by_session: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_session.setdefault(row["session_id"], []).append(row)
    cap = SESSION_TEXT_BYTES // values["last_rows"]
    sessions: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    cost = used = text_bytes = served_rows = 0
    not_found = [i for i in values["session_ids"] if not by_session[i][0]["stored"]]
    asked = [i for i in values["session_ids"] if by_session[i][0]["stored"]]
    for session_id in asked:
        if sessions and remaining_ms is not None and remaining_ms() < masked.MIN_REMAINING_MS:
            break
        mine = by_session[session_id]
        items = [slicing.masked_item(row, cap) for row in mine if row["event_id"] is not None]
        out = {
            "session_id": session_id,
            "rows": [item for item, _ in items],
            "conflicts": list(mine[0]["conflicted_grain_keys"]),
        }
        cost += masked._cost(out)
        if sessions and cost > masked.SESSION_BUDGET_BYTES:
            break
        sessions.append(out)
        served_rows += len(items)
        for item, row_counts in items:
            used += len((item["text"] or "").encode("utf-8"))
            text_bytes += item["masked_bytes"]
            masked._add(counts, row_counts)
    envelope = {
        "sessions": sessions,
        "not_found": not_found,
        "unserved": asked[len(sessions) :],
        "served_bytes": used,
        "detector": fingerprint(masked.PROFILE),
        "data_class": masked.UNTRUSTED,
    }
    return [envelope], masked.Served(served_rows, text_bytes, counts)
