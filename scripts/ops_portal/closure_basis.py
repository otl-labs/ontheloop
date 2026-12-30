"""The closing records update_rec's gate accepts beside a holds verdict: their builders, and basis_refusal bound to the
source registry.

The rule itself is src/row_rules/closure_record.py, which the ops writer evaluates too; closing_record_gate.py is
the one caller here that raises. A basis says the closer is acting on its own class of rec; it does not prove the
monitor's reading. An attested record is the caller's claim that the operator approved: only its shape is checked.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from scripts.ops_portal.registered_probes import monitor_closed_prefixes
from src.row_rules import closure_record
from src.row_rules.closure_record import (  # noqa: F401 -- the rule's own names, kept importable here
    CI_RCA_MONITOR_FILE,
    CLOSURE_BASES,
    MAX_REF,
    MONITOR_CLEARED,
    OPERATOR_APPROVAL,
    STALE_NO_RECURRENCE,
    SYNTHETIC_PROBE,
    SYNTHETIC_PROBE_FINGERPRINT,
    attested_refusal,
    valid_approval_ref,
)


def basis_record_for(rec_id: str, basis: str = STALE_NO_RECURRENCE) -> dict:
    return {"rec_id": rec_id, "basis": basis}


def attested_record_for(rec_id: str, approval_ref: str, closure_verdict: str) -> dict:
    return {
        "rec_id": rec_id,
        "attested": OPERATOR_APPROVAL,
        "approval_ref": approval_ref,
        "closure_verdict": closure_verdict,
    }


def basis_refusal(basis: object, existing: dict, stored_ctx: dict, *, now: Optional[datetime] = None) -> Optional[str]:
    """Why the stored row does not support `basis` under the registry's monitor-closed probes, or None when it does."""
    return closure_record.basis_refusal(basis, existing, stored_ctx, prefixes_for=monitor_closed_prefixes, now=now)
