"""CI-RCA timestamp-based inactivity sweep (ci-rca-identity-lifecycle).

CLI backstop: bin/venv-python -m scripts.ci_rca.inactivity_sweep

Reads every OPEN source=ci_rca rec via the DuckLake reader NAMED VERBS (Decision 84 I-3 /
Decision 88 -- scripts.ops_portal.ci_rca_lifecycle.list_open_ci_rca_recs; no ad-hoc re-fetch) and
closes those satisfying the purely TIMESTAMP-based deterministic inactivity predicate
(ci_rca_lifecycle.is_inactive) through the ops portal (update_rec, resolution=stale_no_recurrence,
with the last_seen + age proof recorded in the closure). Each close passes the closure-basis record
{rec_id, basis: stale_no_recurrence} as acceptance_verdict; update_rec's gate (closing_record_gate.py)
recomputes the basis from the stored row, and a refused close leaves the rec open, is listed under "refused" and
turns the run red. Portal-only writes (Decision 84); never re-stages from a read cache.

Run by .github/workflows/ci-rca-inactivity-sweep.yml on a weekly schedule + workflow_dispatch.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from scripts.ops_portal import inactivity_predicate
from scripts.ops_portal.ci_rca_lifecycle import is_inactive, list_open_ci_rca_recs
from scripts.ops_portal.closure_basis import basis_record_for
from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused, closure_stamps_applicable

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

_RESOLUTION = "stale_no_recurrence"


def find_inactive_recs(rows: list[dict[str, Any]], *, now: "datetime | None" = None) -> list[dict[str, Any]]:
    """Filter parsed source=ci_rca rows (as returned by list_open_ci_rca_recs) down to those
    satisfying the timestamp-based inactivity predicate. Pure function -- no portal I/O."""
    inactive: list[dict[str, Any]] = []
    for row in rows:
        ctx = row.get("_ctx") or {}
        created = str(row.get("created_timestamp") or "")
        if is_inactive(ctx, created, now=now):
            inactive.append(row)
    return inactive


def close_inactive_recs(
    rows: list[dict[str, Any]], *, profile: str | None = None, dry_run: bool = False
) -> tuple[list[str], list[str]]:
    """Close each row via the ops portal with a recorded proof (last_seen/created age). Returns
    (closed, refused): the rec ids actually closed and those update_rec's gate refused (both empty
    under --dry-run). A refusal leaves the rec open and the pass goes on."""
    from scripts.ops_data_portal import update_rec  # noqa: PLC0415

    closed: list[str] = []
    refused: list[str] = []
    for row in rows:
        rec_id = str(row.get("id"))
        ctx = row.get("_ctx") or {}
        last_seen = ctx.get("last_seen") or row.get("created_timestamp")
        created = row.get("created_timestamp")
        proof = f"last_seen={last_seen!r}, created_timestamp={created!r}"
        if dry_run:
            logger.info("[DRY-RUN] would close %s (stale_no_recurrence; %s)", rec_id, proof)
            continue
        # Decision 186: the programmatic waiver -- without it the closure gate wedges this
        # scheduled workflow on any escape-classified inactive rec. Necessary and kept; the
        # D-B1 mitigation is the preflight gauge surfacing OPEN escape recs, not a narrowing
        # of this exemption. Threaded only when closure_stamps_applicable(ctx) -- the already-
        # parsed context this row holds -- so a blob-less row omits the stamp instead of hitting
        # update_rec's closure-stamp precondition.
        closure_waiver_category: str | None = None
        closure_waiver_reason: str | None = None
        if closure_stamps_applicable(ctx):
            closure_waiver_category = "stale_no_recurrence"
            closure_waiver_reason = f"stale_no_recurrence: {proof}"
        try:
            update_rec(
                rec_id,
                {
                    "status": "closed",
                    "resolution": f"CI-RCA inactivity sweep: resolution=stale_no_recurrence. Proof: {proof}.",
                },
                profile=profile,
                closure_waiver_category=closure_waiver_category,
                closure_waiver_reason=closure_waiver_reason,
                acceptance_verdict=basis_record_for(rec_id),
            )
        except AcceptanceVerdictRefused as exc:
            logger.error("[CI-RCA SWEEP] closure-basis refusal %s: %s", rec_id, exc)
            refused.append(rec_id)
            continue
        logger.info("Closed %s (stale_no_recurrence; %s)", rec_id, proof)
        closed.append(rec_id)
    return closed, refused


def run_sweep(*, profile: str | None = None, dry_run: bool = False, now: "datetime | None" = None) -> dict[str, Any]:
    rows = list_open_ci_rca_recs(profile=profile)
    inactive = find_inactive_recs(rows, now=now)
    closed, refused = close_inactive_recs(inactive, profile=profile, dry_run=dry_run)
    return {
        "open_count": len(rows),
        "inactive_count": len(inactive),
        "closed": closed,
        "refused": refused,
        "dry_run": dry_run,
        "swept_at": datetime.now(timezone.utc).isoformat(),
    }


def reconcile_refused(refused_ids: set[str], *, profile: str | None = None, now: "datetime | None" = None) -> dict[str, int]:
    """Decision 298 cl.5 reconcile: re-derive the denominator from the reader and the predicate itself (never the
    sweep's own selection), counting inactive open ci_rca recs not named in refused_ids."""
    rows = list_open_ci_rca_recs(profile=profile)
    inactive = [
        r
        for r in rows
        if inactivity_predicate.is_inactive(r.get("_ctx") or {}, str(r.get("created_timestamp") or ""), now=now)
    ]
    unaccounted = [r for r in inactive if str(r.get("id")) not in refused_ids]
    return {"inactive": len(inactive), "named_refused": len(inactive) - len(unaccounted), "unaccounted": len(unaccounted)}


def _parse_now(raw: str) -> datetime:
    parsed = inactivity_predicate._parse_ts(raw)
    if parsed is None:
        raise ValueError(f"--now {raw!r} is not an ISO-8601 time")
    if parsed > datetime.now(timezone.utc):
        raise ValueError(f"--now {raw!r} is in the future")
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CI-RCA timestamp-based inactivity sweep.")
    parser.add_argument("--profile", default=None, help="AWS profile override")
    parser.add_argument("--dry-run", action="store_true", help="Report candidates without closing")
    parser.add_argument("--now", default=None, help="ISO-8601 UTC time to evaluate the predicate at (dry-run only)")
    parser.add_argument(
        "--reconcile-refused", default=None, help="comma-joined refused rec ids; print SWEEP_RECONCILE (dry-run only)"
    )
    args = parser.parse_args(argv)
    if (args.now is not None or args.reconcile_refused is not None) and not args.dry_run:
        print("--now and --reconcile-refused are valid only with --dry-run", file=sys.stderr)
        return 2
    now = None
    if args.now is not None:
        try:
            now = _parse_now(args.now)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    if args.reconcile_refused is not None:
        named = {r.strip() for r in args.reconcile_refused.split(",") if r.strip()}
        counts = reconcile_refused(named, profile=args.profile, now=now)
        print(
            f"SWEEP_RECONCILE inactive={counts['inactive']} named_refused={counts['named_refused']} "
            f"unaccounted={counts['unaccounted']}"
        )
        return 1 if counts["unaccounted"] else 0

    result = (
        run_sweep(profile=args.profile, dry_run=args.dry_run, now=now)
        if now
        else run_sweep(profile=args.profile, dry_run=args.dry_run)
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if result.get("refused") else 0


if __name__ == "__main__":
    sys.exit(main())
