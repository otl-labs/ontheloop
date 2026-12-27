"""The persona-record reads helpers, moved out of keyed_run.py (Decision 128 relief); standard library only."""

from __future__ import annotations

import json
from typing import Any

MAX_READS = 2000


def reads(events: Any) -> tuple[list[dict[str, Any]], bool] | None:
    turns = events.get("turns") if isinstance(events, dict) else None
    if not isinstance(turns, list):
        return None
    found: list[dict[str, Any]] = []
    dropped = False
    for turn in turns:
        rows = turn.get("reads") if isinstance(turn, dict) else None
        if rows is None:
            continue
        if not isinstance(rows, list):
            return None
        for row in rows:
            if not isinstance(row, dict):
                return None
            if len(found) >= MAX_READS:
                dropped = True
            else:
                found.append(row)
    return found, dropped


def clean_path(value: Any) -> str:
    return "/".join(p for p in str(value).split("/") if p not in ("", "."))


def not_examined(body: Any, read_rows: list[dict[str, Any]]) -> list[str] | None:
    """The files reference_hits lists outside the bundle that no head read opened, best-placed in any term's hits first."""
    hits = body.get("reference_hits") if isinstance(body, dict) else None
    if isinstance(hits, str):
        try:
            hits = json.loads(hits)
        except (ValueError, RecursionError):
            return None
    if not isinstance(hits, dict):
        return None
    read = {
        clean_path(r.get("path"))
        for r in read_rows
        if r.get("tree") == "head" and r.get("op") == "read" and r.get("result") == "ok"
    }
    place: dict[str, int] = {}
    for term in hits.get("terms") or []:
        for index, hit in enumerate((term.get("hits") or []) if isinstance(term, dict) else []):
            path = clean_path(hit.get("path")) if isinstance(hit, dict) else ""
            if path and hit.get("in_bundle") is False and path not in read:
                place[path] = min(index, place.get(path, index))
    return sorted(place, key=lambda path: (place[path], path))
