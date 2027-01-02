"""The reversal-condition predicates that only this repository has (rec-8089).

scripts/preflight/decision_conditions.py loads this module by name, and evaluates without it where it does not ship.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from scripts.paths import role
from scripts.platform_roadmap_state import load
from scripts.preflight import corpus_measures


def roadmap_items_complete(items: list[str], roadmap_path: str | Path | None = None) -> bool:
    """True iff every tier item id in `items` is status 'complete' with every exit criterion 'met'.

    Validates every id exists in the roadmap FIRST, raising KeyError naming every missing id --
    before evaluating completeness of any item. This ordering matters: checking completeness
    first would mask a missing id behind an earlier item's incompleteness (fail-loud, not
    fail-partial). A 'rehomed' exit criterion status does NOT satisfy this predicate -- only
    'met' does; TierItem._normalize_exit_criteria also coerces a bare-string legacy criterion to
    status 'open', so it does not satisfy it either.
    """
    doc = load(Path(roadmap_path) if roadmap_path is not None else role("roadmap"))
    by_id = {item.id: item for item in doc.tier_items}

    missing = [item_id for item_id in items if item_id not in by_id]
    if missing:
        raise KeyError(f"unknown tier item id(s): {missing}")

    return all(
        by_id[item_id].status == "complete" and all(c.status == "met" for c in by_id[item_id].exit_criteria)
        for item_id in items
    )


def decision_index_bytes_exceed(max_bytes: int, index_path: str | Path | None = None) -> bool:
    """True iff the decision index file is strictly larger than `max_bytes` (Decision 179)."""
    return corpus_measures.index_bytes(index_path) > max_bytes


def decision_entries_per_plan_exceed(window_days: int, max_entries_per_plan: float, as_of: date | None = None) -> bool:
    """True iff new Decision entries per added plan over the `window_days` window ending at as_of exceed the cap.

    Reads git history, so it is registered gate=False; raises on a shallow clone rather than guessing.
    """
    entries, plans = corpus_measures.entries_per_plan(window_days, as_of)
    return entries / plans > max_entries_per_plan


def register(register_predicate: Callable[..., Callable[[Callable[..., bool]], Any]]) -> None:
    """Register each one with the caller's own registry, which is another one when the monitor runs as a script."""
    register_predicate("roadmap_items_complete")(roadmap_items_complete)
    register_predicate("decision_index_bytes_exceed")(decision_index_bytes_exceed)
    register_predicate("decision_entries_per_plan_exceed", gate=False)(decision_entries_per_plan_exceed)
