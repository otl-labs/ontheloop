"""The closure bases and the attested record kind update_rec's gate accepts beside a holds verdict.

A leaf: closure_gate.assert_closure_basis is the one caller that raises. Every basis is decided from the STORED row,
the source registry and the clock, never from the write, a subprocess or the network (Decision 210 cl.1), so the same
rule can move into the writer. A basis says the closer is acting on its own class of rec; it does not prove the
monitor's reading. An attested record is the caller's claim that the operator approved: only its shape is checked.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Optional

from scripts.ops_portal.inactivity_predicate import INACTIVITY_MIN_AGE_DAYS, INACTIVITY_WINDOW_DAYS, is_inactive
from scripts.ops_portal.registered_probes import starts_with_monitor_closed_probe

STALE_NO_RECURRENCE = "stale_no_recurrence"
MONITOR_CLEARED = "monitor_cleared"
SYNTHETIC_PROBE = "synthetic_probe"
CLOSURE_BASES: frozenset[str] = frozenset({STALE_NO_RECURRENCE, MONITOR_CLEARED, SYNTHETIC_PROBE})

OPERATOR_APPROVAL = "operator_approval"
_ATTESTED_KEYS = frozenset({"rec_id", "attested", "approval_ref", "closure_verdict"})
MAX_REF = 200

# The one ci_rca monitor that files and closes its own rec shares its source with real CI failures, so its row is told
# apart by the file it stamps.
CI_RCA_MONITOR_FILE = "scripts/ci_rca/dedup.py"

SYNTHETIC_PROBE_FINGERPRINT = hashlib.sha256(b"dedup-probe-synthetic-marker").hexdigest()


def basis_record_for(rec_id: str, basis: str = STALE_NO_RECURRENCE) -> dict:
    return {"rec_id": rec_id, "basis": basis}


def attested_record_for(rec_id: str, approval_ref: str, closure_verdict: str) -> dict:
    return {
        "rec_id": rec_id,
        "attested": OPERATOR_APPROVAL,
        "approval_ref": approval_ref,
        "closure_verdict": closure_verdict,
    }


def valid_approval_ref(ref: object) -> bool:
    return isinstance(ref, str) and 0 < len(ref) <= MAX_REF and not any(c.isspace() for c in ref)


def attested_refusal(record: dict) -> Optional[str]:
    if set(record) != _ATTESTED_KEYS:
        return f"an attested record carries exactly {sorted(_ATTESTED_KEYS)}"
    if record["attested"] != OPERATOR_APPROVAL:
        return f"unknown attestation {record['attested']!r}"
    if not valid_approval_ref(record["approval_ref"]):
        return f"the approval reference must be a token with no whitespace, at most {MAX_REF} characters"
    if not isinstance(record["closure_verdict"], str) or not record["closure_verdict"]:
        return "an attested record names its closure verdict"
    return None


def basis_refusal(basis: object, existing: dict, stored_ctx: dict, *, now: Optional[datetime] = None) -> Optional[str]:
    """Why the stored row does not support `basis`, or None when it does.

    monitor_cleared needs a stored acceptance that starts with a probe the source registry lists as one a monitor closes
    for the stored source (and the monitor's own file for ci_rca). synthetic_probe asks only that the row has the dedup
    probe's recorded shape
    (source ci_rca and its fixed fingerprint)."""
    source = existing.get("source")
    if not isinstance(basis, str) or basis not in CLOSURE_BASES:
        return f"unknown basis {basis!r}"
    if basis == MONITOR_CLEARED:
        acceptance = existing.get("acceptance")
        if not (
            isinstance(source, str) and isinstance(acceptance, str) and starts_with_monitor_closed_probe(acceptance, source)
        ):
            return f"the stored acceptance does not start with a registered probe that a monitor closes for source {source!r}"
        if source == "ci_rca" and existing.get("file") != CI_RCA_MONITOR_FILE:
            return f"the stored ci_rca row names {existing.get('file')!r}, not {CI_RCA_MONITOR_FILE}"
        return None
    if source != "ci_rca":
        return f"the stored source is {source!r}, not ci_rca"
    if basis == SYNTHETIC_PROBE:
        if stored_ctx.get("fingerprint") != SYNTHETIC_PROBE_FINGERPRINT:
            return "the stored fingerprint is not the synthetic probe's"
        return None
    created = str(existing.get("created_timestamp") or "")
    if not is_inactive(stored_ctx, created, now=now):
        return (
            f"the stored row is not inactive (last_seen={stored_ctx.get('last_seen')!r}, created_timestamp={created!r}; "
            f"needs last_seen older than {INACTIVITY_WINDOW_DAYS} days and age >= {INACTIVITY_MIN_AGE_DAYS} days)"
        )
    return None
