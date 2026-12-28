"""Masked literal search of one session's transcript for transcript_search_masked (Decision 239 cl.2).

Each row's WHOLE payload is masked with the read_masked profile first and the pattern is found in the masked UTF-8 bytes, so a
value the mask hides can never be found. Offsets are masked-byte offsets transcript_row_masked accepts; case_insensitive folds
ASCII only (bytes.lower()), which keeps them exact. The pattern is never logged and never reaches SQL.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from src.lambdas.ducklake_telemetry_content_reader import masked
from src.sensitive_values import fingerprint, mask

MAX_HITS_PER_ROW = 3
MAX_ROW_BYTES = 1024 * 1024
_MARKER = re.compile(rb"\[REDACTED:([^\]]*)\]")


def _find(haystack: bytes, needle: bytes) -> list[int]:
    found: list[int] = []
    at = haystack.find(needle)
    while at >= 0:
        found.append(at)
        at = haystack.find(needle, at + len(needle))
    return found


def _snippet(payload: bytes, offset: int, length: int, cap: int) -> tuple[str, dict[str, int]]:
    """(text, mask_counts): about *cap* bytes around the match, on UTF-8 boundaries and never inside a redaction marker.

    A marker the window would cut is left out, unless the match itself overlaps it: then it is kept whole, past *cap*.
    """
    start = max(0, offset - max(0, cap - length) // 2)
    end = min(len(payload), start + cap)
    while start < len(payload) and payload[start] & 0xC0 == 0x80:
        start += 1
    while end < len(payload) and end > 0 and payload[end] & 0xC0 == 0x80:
        end -= 1
    spans = [(m.start(), m.end(), m.group(1).decode("utf-8")) for m in _MARKER.finditer(payload)]
    for first, stop, _ in spans:
        if first < start < stop:
            start = stop if stop <= offset else first
        if first < end < stop:
            end = first if first >= offset + length else stop
    end = max(start, end)
    counts: dict[str, int] = {}
    for first, stop, name in spans:
        if start <= first and stop <= end:
            counts[name] = counts.get(name, 0) + 1
    return payload[start:end].decode("utf-8"), counts


def _key(row: dict[str, Any]) -> dict[str, Any]:
    return {name: row[name] for name in ("session_id", "producer", "event_id", "parser_version")}


def _unscanned(row: dict[str, Any], reason: str) -> dict[str, Any]:
    size = row["content_bytes"]
    return {**_key(row), "content_bytes": None if size is None else int(size), "reason": reason}


def serve_search(
    rows: list[dict[str, Any]], values: dict[str, Any], remaining_ms: Callable[[], float] | None
) -> tuple[list[dict[str, Any]], masked.Served]:
    """One envelope row {hits, counts, mask_counts, rows_scanned, unscanned, conflicts, complete, truncated, next_from_row...}.

    Every row from from_row on is searched and counted; max_hits (0 means counts only) bounds only the hits returned, at row
    boundaries (the first row with hits is always served, cut to max_hits). The scan stops, once a row has been consumed, when
    the remaining time falls below masked.MIN_REMAINING_MS. complete is true only when every row from from_row on with a
    stored payload was searched and the read reports no conflicted grain key; truncated when hits were held back by max_hits
    or the scan stopped. next_from_row is the first row whose hits were held back or that was not reached.
    """
    anchored = [r for r in rows if r["event_id"] is not None]
    total_rows = int(rows[0]["total_rows"]) if rows else 0
    conflicts = list(rows[0]["conflicted_grain_keys"]) if rows else []
    pattern = values["pattern"].encode("utf-8")
    fold = values["case_insensitive"]
    needle = pattern.lower() if fold else pattern
    max_hits, first_row = values["max_hits"], values["from_row"]
    hits: list[dict[str, Any]] = []
    unscanned: list[dict[str, Any]] = []
    per_purpose: dict[str, int] = {}
    counts: dict[str, int] = {}
    total = matched = scanned = served_rows = served_bytes = 0
    held: int | None = None
    stopped: int | None = None
    oversized = cut = False
    for index, row in enumerate(anchored):
        if index and remaining_ms is not None and remaining_ms() < masked.MIN_REMAINING_MS:
            stopped = first_row + index
            unscanned.extend(_unscanned(r, "time_budget") for r in anchored[index:])
            break
        if int(row["content_bytes"] or 0) > MAX_ROW_BYTES:
            oversized = True
            unscanned.append(_unscanned(row, "too_large"))
            continue
        raw = masked._raw_text(row)
        if raw is None:
            unscanned.append(_unscanned(row, "omitted"))
            continue
        payload = mask(raw[1], masked.PROFILE).text.encode("utf-8")
        scanned += 1
        offsets = _find(payload.lower() if fold else payload, needle)
        if not offsets:
            continue
        matched += 1
        total += len(offsets)
        per_purpose[row["purpose"]] = per_purpose.get(row["purpose"], 0) + len(offsets)
        if not max_hits or held is not None:
            continue
        chosen = offsets[:MAX_HITS_PER_ROW]
        if hits and len(hits) + len(chosen) > max_hits:
            held = first_row + index
            continue
        cut = cut or len(chosen) > max_hits
        chosen = chosen[:max_hits]
        served_rows += 1
        masked_sha256 = masked._sha256(payload)
        for offset in chosen:
            snippet, snippet_counts = _snippet(payload, offset, len(needle), values["snippet_bytes"])
            served_bytes += len(snippet.encode("utf-8"))
            masked._add(counts, snippet_counts)
            hits.append(
                {
                    **_key(row),
                    "step": int(row["step"]),
                    "purpose": row["purpose"],
                    "offset": offset,
                    "row_matches": len(offsets),
                    "content_sha256": row["content_sha256"],
                    "masked_sha256": masked_sha256,
                    "snippet": snippet,
                }
            )
    resume = held if held is not None else stopped
    envelope = {
        "hits": hits,
        "counts": {"total": total, "per_purpose": per_purpose, "rows_matched": matched},
        "mask_counts": counts,
        "rows_scanned": scanned,
        "unscanned": unscanned,
        "conflicts": conflicts,
        "complete": stopped is None and not oversized and not conflicts,
        "truncated": cut or resume is not None,
        "next_from_row": resume,
        "total_rows": total_rows,
        "detector": fingerprint(masked.PROFILE),
        "data_class": masked.UNTRUSTED,
    }
    return [envelope], masked.Served(served_rows, served_bytes, counts)
