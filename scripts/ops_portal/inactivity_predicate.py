"""The inactivity predicate the ci_rca lifecycle and the sweep read; it lives with the closing rule that shares it."""

from __future__ import annotations

from src.row_rules.closure_record import INACTIVITY_MIN_AGE_DAYS, INACTIVITY_WINDOW_DAYS, _parse_ts, is_inactive

__all__ = ["INACTIVITY_MIN_AGE_DAYS", "INACTIVITY_WINDOW_DAYS", "_parse_ts", "is_inactive"]
