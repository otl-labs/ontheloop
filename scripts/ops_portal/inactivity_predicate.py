"""Timestamp inactivity predicate, a stdlib-only leaf shared by the ci_rca lifecycle and the closure gate.

It lives apart from ci_rca_lifecycle.py so closure_gate.py can call it without importing a module that itself imports
closure_gate.py (an import cycle, and a wider import closure for every closure_gate consumer).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

# Timestamp-based inactivity-close bounds (purely deterministic; Decision 103 boundary).
INACTIVITY_WINDOW_DAYS = 30
INACTIVITY_MIN_AGE_DAYS = 14


def is_inactive(
    context_v2_json: dict,
    created_timestamp: str,
    *,
    inactivity_window_days: int = INACTIVITY_WINDOW_DAYS,
    min_age_days: int = INACTIVITY_MIN_AGE_DAYS,
    now: Optional[datetime] = None,
) -> bool:
    """Purely TIMESTAMP-based deterministic inactivity predicate (Decision 103 boundary: a
    recorded proof licenses a direct close, no run-history data source needed).

    True iff BOTH: (a) last_seen (falling back to created_timestamp) is older than
    `inactivity_window_days`, AND (b) the rec's created-age is >= `min_age_days`. Both bounds
    must hold -- a rec that is merely old-since-last-seen but was only just created stays open
    (the age floor guards against closing something that never had a chance to recur yet).
    """
    reference = now if now is not None else datetime.now(timezone.utc)
    last_seen_raw = context_v2_json.get("last_seen") or created_timestamp
    last_seen = _parse_ts(last_seen_raw)
    created = _parse_ts(created_timestamp)
    if last_seen is None or created is None:
        return False
    inactive_enough = (reference - last_seen) > timedelta(days=inactivity_window_days)
    old_enough = (reference - created) >= timedelta(days=min_age_days)
    return inactive_enough and old_enough


def _parse_ts(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
