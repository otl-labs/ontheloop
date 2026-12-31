"""Run listings shared by the persona sweeps (rec-6129), the dispatcher integrity check (rec-6672), and the persona
comparison and after-merge reconciles (rec-7798).

GitHub answers a run listing filtered by created with at most 1,000 runs whatever the page, newest first, so one query over a
whole window silently ends there. The window is read in slices (SLICE_HOURS unless the caller asks for shorter ones), each its
own query; a slice that still fills every page returns complete=False, so the caller reds instead of dropping runs.
runs_between reads a closed range instead: one query, halved only where the cap would cut it.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any

from scripts.personas.telemetry_send_cursor import _stamp

SLICE_HOURS = 12
PAGE_SIZE = 100
PAGE_CAP = 10
RESULT_CAP = PAGE_SIZE * PAGE_CAP  # the page after these is empty with total_count 0
Page = Callable[[str], tuple[list[Any], Any]]


class ListingIncomplete(Exception):
    """GitHub did not serve every run of a range."""


class _Unreadable(Exception):
    def __init__(self, stage: str = "", cls: str = "row", tries: int = 0) -> None:
        super().__init__()
        self.stage, self.cls, self.tries = stage, cls, tries


def created_slices(now: datetime, hours: int, size: timedelta = timedelta(hours=SLICE_HOURS)) -> list[str]:
    """Disjoint created ranges covering [now - hours, now] and later, newest first (created_at has one-second grain)."""
    out: list[str] = []
    window, back = timedelta(hours=hours), timedelta(0)
    while back < window:
        start = _stamp(now - min(back + size, window))
        out.append(f"{start}..{_stamp(now - back - timedelta(seconds=1))}" if back else f">={start}")
        back += size
    return out


def list_window(
    fetch: Callable[[str], dict[str, Any]],
    runs_path: str,
    now: datetime,
    hours: int,
    status: str | None,
    size: timedelta = timedelta(hours=SLICE_HOURS),
) -> tuple[list[dict[str, Any]], bool]:
    """Every run created in the window and whether the listing is complete."""
    runs: list[dict[str, Any]] = []
    fixed = {"status": status} if status else {}
    for created in created_slices(now, hours, size):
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


def _created(start: datetime, end: datetime) -> str:
    """GitHub's created filter for [start, end); a bare date is that whole UTC day."""
    if start.time() == time.min and end - start == timedelta(days=1):
        return start.date().isoformat()
    return f"{_stamp(start)}..{_stamp(end - timedelta(seconds=1))}"


def runs_between(page: Page, runs_path: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Every run created in [start, end), newest first; page answers one path's rows and total_count.

    A range at RESULT_CAP is halved, down to one second (created_at's grain), then ListingIncomplete.
    """
    rows: list[Any] = []
    for number in range(1, PAGE_CAP + 1):
        batch, total = page(f"{runs_path}?created={_created(start, end)}&per_page={PAGE_SIZE}&page={number}")
        rows += batch
        counted = total if isinstance(total, int) else 0
        if max(len(rows), counted) >= RESULT_CAP:
            break
        if len(batch) < PAGE_SIZE:
            if counted > len(rows):
                raise ListingIncomplete
            return [r for r in rows if isinstance(r, dict)]
    half = timedelta(seconds=(end - start) // timedelta(seconds=2))
    if not half:
        raise ListingIncomplete
    return [
        *runs_between(page, runs_path, start + half, end),
        *runs_between(page, runs_path, start, start + half),
    ]
