"""Rules for weakening entries on an already-implemented plan (rec-6291, rec-5463). Pure: no git, no I/O.

A plan is implemented when its base document's implementation_declared is truthy (the reading
_common._plan_declared_at_ref uses), so any truthy value fails closed and a PR cannot clear the flag to escape.
"""

from __future__ import annotations

from typing import Iterable


def _implemented(base_doc: dict | None) -> bool:
    return bool((base_doc or {}).get("implementation_declared"))


def _same_reason(head: dict, base: dict) -> bool:
    """Stripped disposition and cite compare, so a whitespace-only edit cannot stand in for a recorded reason."""
    return all(str(head.get(k, "")).strip() == str(base.get(k, "")).strip() for k in ("disposition", "cite"))


def failures(
    plan_rel: str,
    base_doc: dict | None,
    base_entries: list[dict],
    head_entries: list[dict],
    candidate_keys: Iterable[str],
    committed_plans_only: bool,
) -> list[str]:
    """Rule A: an unchanged base entry clears no new candidate; Rule B: a plans-only diff adds no candidate-less key."""
    if not _implemented(base_doc):
        return []
    candidates = set(candidate_keys)
    base_by_key = {e.get("candidate"): e for e in base_entries}
    out: list[str] = []
    for entry in head_entries:
        key = entry.get("candidate")
        if key is None:
            continue
        if key in candidates and key in base_by_key and _same_reason(entry, base_by_key[key]):
            out.append(
                f"weakening-dispositions: candidate {key!r} is matched only by a base entry of implemented plan "
                f"{plan_rel} -- change that entry's disposition or cite in this diff to record this change's reason"
            )
        elif committed_plans_only and key not in candidates and key not in base_by_key:
            out.append(
                f"weakening-dispositions: plans-only diff adds entry {key!r} with no candidate to implemented plan "
                f"{plan_rel} -- record it in the PR that makes the change"
            )
    return out
