"""Cursor of the persona telemetry sweep: handled runs plus the per-run streak of a transient unreadable read (rec-6033).

Holds only run ids, attempts, class tokens and stamps (Decision 290 cl.2).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

PRUNE_AGE = timedelta(hours=96)


def _stamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def load_cursor(path: Path, now: datetime) -> tuple[dict[str, Any], bool]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if _parse(data["baseline_at"]) is None or not isinstance(data["runs"], dict):
            raise ValueError
        if not isinstance(data.get("unreadable"), dict):
            data["unreadable"] = {}
        return data, True
    except (OSError, ValueError, KeyError, TypeError):
        return {"baseline_at": _stamp(now), "runs": {}, "unreadable": {}}, False


def _young(entries: dict[str, Any], now: datetime) -> dict[str, Any]:
    keep = {}
    for rid, entry in entries.items():
        when = _parse(entry.get("recorded_at")) if isinstance(entry, dict) else None
        if when is not None and now - when <= PRUNE_AGE:
            keep[rid] = entry
    return keep


def save_cursor(path: Path, cursor: dict[str, Any], now: datetime) -> None:
    doc = {
        "baseline_at": cursor["baseline_at"],
        "runs": _young(cursor["runs"], now),
        "unreadable": _young(cursor.get("unreadable", {}), now),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(f"{path}.tmp")
    tmp.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
