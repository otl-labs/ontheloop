"""Rejoin of the untrusted trailer verdict artifacts against the census."""

from __future__ import annotations

from typing import Any, Optional

from scripts.ops_portal.closure_gate import ACCEPTANCE_VERDICTS, UNMEASURABLE

ROUTE_JUNIT = "junit"
SOURCE_JUNIT = "junit"


def _clean_records(doc: dict[str, Any], census_entries: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    clean: dict[str, dict[str, Any]] = {}
    for record in doc.get("records") or []:
        if not isinstance(record, dict):
            continue
        rec_id = record.get("rec_id")
        if not isinstance(rec_id, str) or record.get("verdict") not in ACCEPTANCE_VERDICTS:
            continue
        census_entry = census_entries.get(rec_id)
        if census_entry is None or record.get("acceptance_sha256") != census_entry.get("acceptance_sha256"):
            continue
        clean[rec_id] = record
    return clean


def rejoin(
    census_doc: dict[str, Any],
    verdict_doc: dict[str, Any],
    junit_doc: Optional[dict[str, Any]] = None,
) -> dict[str, dict[str, Any]]:
    """Rejoin the (untrusted) static verdict_doc, and optionally the (also untrusted) junit_doc,
    against census_doc's own entries on rec_id + acceptance_sha256 -- mirrors
    scripts.backlog_health.escalate.rejoin_probe_verdicts. A record for a rec_id census never
    sent to evaluate, whose verdict is outside ACCEPTANCE_VERDICTS, or whose acceptance_sha256 no
    longer matches (a stale/tampered artifact) is dropped rather than trusted.

    RAISES if a rec_id carries a clean record in BOTH documents -- two sources for one rec is the
    TAP hazard at the transport layer, and a routing defect must fail the closure rather than
    silently electing a winner.

    junit_doc=None is DISTINCT from a present-but-empty document ({"records": []}): it means the
    junit-verdict job's artifact was never produced at all (e.g. trailer-census itself failed, so
    the CLI adapter refused to write one). In that case every census entry routed to "junit" is
    resolved here to a synthetic report_unavailable/unmeasurable record rather than silently
    carrying no verdict at all -- an absent document and an empty one must not be
    indistinguishable. Returns {rec_id: record} -- the exact shape update_rec's
    acceptance_verdict kwarg expects for that rec."""
    census_entries = {e["rec_id"]: e for e in census_doc.get("entries") or [] if isinstance(e, dict) and e.get("rec_id")}

    clean = _clean_records(verdict_doc, census_entries)
    junit_clean = _clean_records(junit_doc, census_entries) if junit_doc is not None else {}

    overlap = set(clean) & set(junit_clean)
    if overlap:
        raise RuntimeError(
            f"rec_trailer_acceptance rejoin: rec_id(s) {sorted(overlap)} carry a clean record in "
            "BOTH the static and junit verdict documents -- two sources for one rec is a routing "
            "defect, never a winner to elect"
        )
    clean.update(junit_clean)

    if junit_doc is None:
        for rec_id, entry in census_entries.items():
            if entry.get("route") == ROUTE_JUNIT and rec_id not in clean:
                clean[rec_id] = {
                    "rec_id": rec_id,
                    "sha": entry.get("closing_sha") or census_doc.get("sha", "unknown"),
                    "acceptance_sha256": entry.get("acceptance_sha256"),
                    "verdict": UNMEASURABLE,
                    "source": SOURCE_JUNIT,
                    "arm": "report_unavailable",
                }
    return clean
