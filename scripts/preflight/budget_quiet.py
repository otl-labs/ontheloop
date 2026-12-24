"""Read-only --assert probes for budget recs: exit 0 clear, 1 not clear, 2 UNMEASURABLE (never a clear on error)."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, cast

from scripts.preflight import _common, alerts
from src.common.ducklake_reader_client import DuckLakeReader


def _emit(mode: str, scanned: int, matching: int, verdict: str) -> None:
    print(f"{mode}: scanned={scanned} matching={matching} {verdict}")


def _unmeasurable(mode: str, why: str) -> int:
    print(f"{mode}: UNMEASURABLE ({why})")
    return 2


def assert_bypass_quiet(reader: Optional[Any] = None) -> int:
    mode = "bypass-quiet"
    try:
        client = cast(DuckLakeReader, reader or _common._make_reader())
        rows = client.named("budget_bypass_recent")
        if rows is None:
            return _unmeasurable(mode, "no rows returned")
        quiet = len(rows) < alerts.BUDGET_BYPASS_ALERT_THRESHOLD
        _emit(mode, len(rows), len(rows), "clear" if quiet else "not-clear")
        return 0 if quiet else 1
    except Exception as exc:  # noqa: BLE001
        return _unmeasurable(mode, type(exc).__name__)


def assert_breach_quiet(phase: str, reader: Optional[Any] = None, now: Optional[datetime] = None) -> int:
    mode = "breach-quiet"
    if not phase:
        return _unmeasurable(mode, "no phase")
    try:
        client = reader or _common._make_reader()
        rows = client.current_state("ops_recommendations", row_filter="source = 'budget_breach'")
        if rows is None:
            return _unmeasurable(mode, "no rows returned")
        of_phase = [r for r in rows if alerts._dominant_phase_from_context(r.get("context") or "") == phase]
        if not of_phase:
            return _unmeasurable(mode, f"no budget_breach rec of any age carries this phase; scanned={len(rows)}")
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=alerts.BUDGET_ALERT_WINDOW_DAYS)
        matching = 0
        for row in of_phase:
            stamps = [str(row[k]) for k in ("created_timestamp", "last_updated_timestamp") if row.get(k)]
            parsed = [_common._parse_ts_utc(s) for s in stamps]
            if not parsed or any(p is None for p in parsed):
                return _unmeasurable(mode, "unparseable timestamp")
            if any(p > cutoff for p in parsed if p is not None):
                matching += 1
        _emit(mode, len(rows), matching, "clear" if not matching else "not-clear")
        return 1 if matching else 0
    except Exception as exc:  # noqa: BLE001
        return _unmeasurable(mode, type(exc).__name__)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only budget quiet probes (7-day window).")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--assert-bypass-quiet", action="store_true")
    mode.add_argument("--assert-breach-quiet", nargs="?", const="", default=None, metavar="PHASE")
    args = parser.parse_args(argv)
    if args.assert_bypass_quiet:
        return assert_bypass_quiet()
    return assert_breach_quiet(args.assert_breach_quiet)


if __name__ == "__main__":
    sys.exit(main())
