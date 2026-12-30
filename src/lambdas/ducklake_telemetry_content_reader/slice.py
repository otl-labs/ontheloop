"""Masked slice serving for transcript_slice_masked (Decision 239 cl.2): a few steps of one session under a byte budget.

Every row's whole payload is masked with the read_masked profile first, then a row above max_row_bytes is cut to a head and a
tail (never inside a UTF-8 character or a redaction marker) with one elision line; masked_bytes and masked_sha256 always
describe the whole masked payload, so the rest is readable with transcript_row_masked. A near-cap max_bytes may still answer
413 from the handler's response-size guard once JSON escaping is counted, as serve_session does.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from src.lambdas.ducklake_telemetry_content_reader import masked
from src.sensitive_values import fingerprint, mask

_MARKER = re.compile(rb"\[REDACTED:[^\]]*\]")
_ELISION = "[elided {n} bytes of {m}; read the rest with transcript_row_masked offset {x}]"


def _cut_head(payload: bytes, want: int, spans: list[tuple[int, int]]) -> int:
    end = max(0, min(want, len(payload)))
    while 0 < end < len(payload) and payload[end] & 0xC0 == 0x80:
        end -= 1
    for start, stop in spans:
        if start < end < stop:
            end = start
    return end


def _cut_tail(payload: bytes, want: int, spans: list[tuple[int, int]], floor: int) -> int:
    begin = max(floor, len(payload) - max(0, want))
    while begin < len(payload) and payload[begin] & 0xC0 == 0x80:
        begin += 1
    for start, stop in spans:
        if start < begin < stop:
            begin = stop
    return min(max(begin, floor), len(payload))


def _capped(payload: bytes, cap: int) -> tuple[str, int]:
    """(text, elided_bytes): the payload whole when it fits *cap* bytes, else head + elision line + tail within *cap*."""
    if len(payload) <= cap:
        return payload.decode("utf-8"), 0
    total = len(payload)
    line_bound = len(_ELISION.format(n=total, m=total, x=total).encode("utf-8")) + 2
    half = max(0, (cap - line_bound) // 2)
    spans = [m.span() for m in _MARKER.finditer(payload)]
    head = _cut_head(payload, half, spans)
    tail = _cut_tail(payload, half, spans, head)
    elided = tail - head
    line = _ELISION.format(n=elided, m=total, x=head)
    text = payload[:head].decode("utf-8") + "\n" + line + "\n" + payload[tail:].decode("utf-8")
    return text, elided


def masked_item(row: dict[str, Any], cap: int) -> tuple[dict[str, Any], dict[str, int]]:
    """(the row served masked, cut to *cap* bytes, its mask counts): the one shape every multi-row text verb serves."""
    ts = row["event_timestamp"]
    out: dict[str, Any] = {
        "session_id": row["session_id"],
        "producer": row["producer"],
        "event_id": row["event_id"],
        "parser_version": row["parser_version"],
        "event_timestamp": ts.isoformat() if hasattr(ts, "isoformat") else ts,
        "purpose": row["purpose"],
        "origin": row["origin"],
        "omitted_reason": row["content_omitted_reason"],
        "text": None,
        "masked_bytes": 0,
        "masked_sha256": None,
        "elided_bytes": 0,
        "mask_counts": {},
    }
    raw = masked._raw_text(row)
    if raw is None:
        return out, {}
    result = mask(raw[1], masked.PROFILE)
    payload = result.text.encode("utf-8")
    text, elided = _capped(payload, cap)
    out.update(
        text=text,
        masked_bytes=len(payload),
        masked_sha256=masked._sha256(payload),
        elided_bytes=elided,
        mask_counts=result.counts,
    )
    return out, dict(result.counts)


def _resume(row: dict[str, Any], served: list[dict[str, Any]]) -> tuple[int, int | None]:
    """(next_from_step, partial_step) for a stop before *row*: the next step when *row*'s step is already partly served."""
    step = int(row["step"])
    return (step + 1, step) if served[-1]["step"] == step else (step, None)


def serve_slice(
    rows: list[dict[str, Any]], values: dict[str, Any], remaining_ms: Callable[[], float] | None
) -> tuple[list[dict[str, Any]], masked.Served]:
    """One envelope row {rows, total_steps, first_step, last_step, truncated, next_from_step, conflicts, ...}.

    Stops before a row whose text would pass max_bytes (the first row is always served, its cap held to max_bytes) or, once a
    row has been served, when the remaining time falls below masked.MIN_REMAINING_MS; next_from_step is the step to resume
    from. When the stop falls inside a step already partly served, next_from_step is the following step (so a caller that
    resumes always advances) and partial_step names the cut step: its unserved rows are read again with around_event_id and
    radius 0 under a larger max_bytes, or one by one with transcript_row_masked.
    """
    total = int(rows[0]["total_steps"]) if rows else 0
    conflicts = list(rows[0]["conflicted_grain_keys"]) if rows else []
    max_bytes = values["max_bytes"]
    cap = min(values["max_row_bytes"], max_bytes)
    anchored = [r for r in rows if r["event_id"] is not None]
    out_rows: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    used = text_bytes = 0
    next_from: int | None = None
    partial: int | None = None
    for row in anchored:
        if out_rows and remaining_ms is not None and remaining_ms() < masked.MIN_REMAINING_MS:
            next_from, partial = _resume(row, out_rows)
            break
        item, row_counts = masked_item(row, cap)
        item = {"step": int(row["step"]), **item}
        size = len((item["text"] or "").encode("utf-8"))
        if out_rows and used + size > max_bytes:
            next_from, partial = _resume(row, out_rows)
            break
        used += size
        out_rows.append(item)
        text_bytes += item["masked_bytes"]
        masked._add(counts, row_counts)
    called = [r["step"] for r in out_rows if r["step"] >= 1]
    envelope = {
        "rows": out_rows,
        "total_steps": total,
        "first_step": min(called) if called else 0,
        "last_step": max(called) if called else 0,
        "truncated": next_from is not None,
        "next_from_step": next_from,
        "partial_step": partial,
        "served_bytes": used,
        "conflicts": conflicts,
        "detector": fingerprint(masked.PROFILE),
        "data_class": masked.UNTRUSTED,
    }
    return [envelope], masked.Served(len(out_rows), text_bytes, counts)
