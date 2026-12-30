"""update_rec's gate on a closing record (Decisions 201 and 316): the rule the ops writer shares, raised as client errors.

The rule is src/row_rules/closure_record.py. A supplied record is checked on every write whose resulting status is bound, a
re-close and a move between bound statuses included. A write that supplies no record is refused when it moves a rec into a
bound status from any other status. Nothing here writes, retries or downgrades a status.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused, AwaitingProofRefused, bound_statuses
from scripts.ops_portal.registered_probes import monitor_closed_prefixes
from src.row_rules.closure_record import (  # noqa: F401 -- the rule's own names, kept importable beside the gate
    AWAITING_PROOF_TAG,
    awaits_proof,
    closure_refusal,
    holds_record_for,
    verdict_refusal,
)


def assert_acceptance_verdict(
    existing_status: Optional[str],
    new_status: Optional[str],
    rec_id: str,
    acceptance: Optional[str],
    closing_sha: Optional[str],
    record: Optional[dict],
) -> None:
    """Raise AcceptanceVerdictRefused iff the resulting status is bound ({closed, declined, superseded}) and either a
    supplied `record` is not a holds verdict correctly keyed to `rec_id`, the sha256 of the CURRENT `acceptance` text,
    and `closing_sha` (the existing status does not matter, so a re-close and a move between bound statuses are checked
    too), or no record is supplied and the write moves the status (a write that leaves it as it was needs none).

    `closing_sha` is compared against `record["sha"]` as an INDEPENDENT gate input, supplied by
    the caller from its own commit_sha, never read back out of `record` itself -- doing the
    latter would make the sha arm a self-comparison, vacuously true in production while a direct
    call to this predicate (as in the VP suite) still stayed green.
    """
    reason = verdict_refusal(existing_status, new_status, rec_id, acceptance, closing_sha, record, resolved=bound_statuses())
    if reason is not None:
        raise AcceptanceVerdictRefused(f"{rec_id}: {reason}")


def assert_closure_basis(
    existing: dict,
    merged: dict,
    rec_id: str,
    closing_sha: Optional[str],
    record: Optional[dict],
    *,
    now: Optional[datetime] = None,
) -> None:
    """update_rec's acceptance-side gate: src/row_rules/closure_record.py's closure_refusal over the row the reader served,
    raised as AwaitingProofRefused or AcceptanceVerdictRefused. It runs after update_rec's Decision 186 obligation."""
    refusal = closure_refusal(
        existing,
        merged,
        rec_id,
        closing_sha,
        record,
        resolved=bound_statuses(),
        prefixes_for=monitor_closed_prefixes,
        now=now,
    )
    if refusal is not None:
        raise (AwaitingProofRefused if refusal.awaiting_proof else AcceptanceVerdictRefused)(f"{rec_id}: {refusal.reason}")
