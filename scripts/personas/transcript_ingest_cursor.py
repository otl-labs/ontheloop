"""Cursor and token vocabulary of the persona transcript ingest sweep (rec-6170; Decision 304).

Holds only run ids, attempts, job and route names, sha hex, class tokens and stamps (Decision 290 cl.2). The send sweep's
cursor is a different file; _stamp and _parse are reused from it.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.personas.telemetry_send_cursor import _parse, _stamp

RUN_PRUNE = timedelta(hours=48)
KEY_PRUNE = timedelta(days=8)

DONE, HELD, REFUSED, DEFERRED = "done", "held", "refused", "deferred"
INGESTED, NOTHING_OWED = "ingested", "nothing_owed"
WRITER_TOKENS = frozenset(
    {"staging_disabled", "tenant_unresolved", "bad_request", "grain_conflict", "blob_not_verified", "blob_store_access"}
)
CURABLE = WRITER_TOKENS | {"writer_other", "held_streak", "aging"}
PENDING = frozenset({"held", "incomplete", "deferred", "deferred_run"})
DELIVERED = frozenset({INGESTED, NOTHING_OWED})
RUN_FINAL = frozenset(
    {
        "accounted",
        "red",
        "foreign",
        "no_upload",
        "upload_failed",
        "no_artifact",
        "expired_unseen",
        "pre_capture",
        "baselined_pre_capture",
        "baselined_capture_era",
        "unreadable",
        "account_late",
    }
)


def route_rank(token: str) -> int:
    """Higher wins when one route printed several tokens: any other red, then delivered, curable reds, held, deferred."""
    if token in DELIVERED:
        return 3
    if token in CURABLE:
        return 2
    if token in PENDING:
        return 1
    return 4


def key_name(rid: str, attempt: int, job: str, route: str) -> str:
    return f"{rid}/{attempt}/{job}/{route}"


def empty(now: datetime) -> dict[str, Any]:
    return {"baseline_at": _stamp(now), "runs": {}, "unreadable": {}, "shas": {}, "keys": {}}


def load(path: Path, now: datetime) -> tuple[dict[str, Any], bool]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if _parse(data["baseline_at"]) is None or not isinstance(data["runs"], dict):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return empty(now), False
    for name in ("unreadable", "shas", "keys"):
        if not isinstance(data.get(name), dict):
            data[name] = {}
        data[name] = {k: v for k, v in data[name].items() if isinstance(v, dict)}
    data["runs"] = {k: v for k, v in data["runs"].items() if isinstance(v, dict)}
    return data, True


def _young(entries: dict[str, Any], now: datetime, age: timedelta) -> dict[str, Any]:
    keep = {}
    for name, entry in entries.items():
        when = _parse(entry.get("recorded_at")) if isinstance(entry, dict) else None
        if when is not None and now - when <= age:
            keep[name] = entry
    return keep


def prune_keys(cursor: dict[str, Any], listed: set[str], now: datetime) -> None:
    """Drop a key past 8 days only once it is absent from a complete listing (S3 expiry is asynchronous)."""
    keys = cursor["keys"]
    for name in list(keys):
        entry = keys[name]
        when = _parse(entry.get("recorded_at")) if isinstance(entry, dict) else None
        if name not in listed and (when is None or now - when > KEY_PRUNE):
            del keys[name]


def save(path: Path, cursor: dict[str, Any], now: datetime) -> None:
    doc = {
        "baseline_at": cursor["baseline_at"],
        "runs": _young(cursor["runs"], now, RUN_PRUNE),
        "unreadable": _young(cursor["unreadable"], now, RUN_PRUNE),
        "shas": _young(cursor["shas"], now, RUN_PRUNE),
        "keys": cursor["keys"],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(f"{path}.tmp")
    tmp.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
