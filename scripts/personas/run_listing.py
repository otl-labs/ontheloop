"""Run listing shared by the persona telemetry and transcript sweeps (rec-6129).

GitHub answers a run listing filtered by created with at most 1,000 runs whatever the page, newest first, so one query over a
whole window silently ends there. The window is read as SLICE_HOURS slices, each its own query; a slice that still fills
every page returns complete=False, so the sweep reds instead of dropping runs.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from scripts.personas.telemetry_send_cursor import _stamp

SLICE_HOURS = 12
PAGE_SIZE = 100
PAGE_CAP = 10


class _Unreadable(Exception):
    def __init__(self, stage: str = "", cls: str = "row", tries: int = 0) -> None:
        super().__init__()
        self.stage, self.cls, self.tries = stage, cls, tries


def created_slices(now: datetime, hours: int) -> list[str]:
    """Disjoint created ranges covering [now - hours, now] and later, newest first (created_at has one-second grain)."""
    out: list[str] = []
    for back in range(0, hours, SLICE_HOURS):
        start = _stamp(now - timedelta(hours=min(back + SLICE_HOURS, hours)))
        out.append(f"{start}..{_stamp(now - timedelta(hours=back, seconds=1))}" if back else f">={start}")
    return out


def list_window(
    fetch: Callable[[str], dict[str, Any]], runs_path: str, now: datetime, hours: int, status: str | None
) -> tuple[list[dict[str, Any]], bool]:
    """Every run created in the window and whether the listing is complete."""
    runs: list[dict[str, Any]] = []
    fixed = {"status": status} if status else {}
    for created in created_slices(now, hours):
        for page in range(1, PAGE_CAP + 1):
            query = urllib.parse.urlencode({"created": created, **fixed, "per_page": PAGE_SIZE, "page": page}, safe=">=")
            try:
                batch = fetch(f"{runs_path}?{query}")["workflow_runs"]
            except (_Unreadable, KeyError, TypeError):
                return runs, False
            runs += [r for r in batch if isinstance(r, dict)]
            if len(batch) < PAGE_SIZE:
                break
        else:
            return runs, False
    return runs, True
