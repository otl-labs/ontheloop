# complexity-waiver: decision-43
#!/usr/bin/env python3
# complexity-waiver: decision-43
"""Pre-session environment and context check.

Thin CLI facade over the scripts/preflight package (T-sloc decomposition). Writes its JSON report through
scripts/session/preflight_report.py, which names the place. Exits 1 on critical failure (wrong venv), 0 otherwise.

Usage:
    bin/venv-python -m scripts.session.preflight
"""

from __future__ import annotations

import argparse
import subprocess  # noqa: F401  (tests/session/preflight/test_env_git.py patches session_preflight.subprocess.run)
import sys
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime, timezone
from pathlib import Path  # noqa: F401  (kept for back-compat test patch targets, e.g. session_preflight.Path.cwd)

from scripts import paths
from scripts.preflight import (
    alerts,
    awaiting_proof,
    aws_infra,
    context_docs,
    decision_conditions,
    emergent_north_star,
    env_git,
    priority_queue,
    prose_context,
    recs_cache,
    sections,
    summary,
    telemetry_health,
)

# Facade re-exports (Decision 80/104 pattern): every public function and every test-referenced
# private symbol from the pre-decomposition module, so `from scripts.session.preflight import X`
# and getattr(session_preflight, X) keep resolving. Consolidated in ONE block (tests/CLAUDE.md --
# ruff format silently drops symbols from a second block of the same module's imports).
from scripts.preflight._common import (  # noqa: F401
    _NON_AUTOMATABLE_SOFTCAP,
    _READER_SENTINEL,
    STRATEGIC_REVIEW_LOOKBACK_DAYS,
    _make_reader,
    _parse_ts_utc,
    _row_ts,
    resolve_aws_profile,
)
from scripts.preflight.alerts import (  # noqa: F401
    _check_budget_bypass_alert,
    _derive_budget_bypass_recent,
)
from scripts.preflight.aws_infra import (  # noqa: F401
    _handle_credentials_startup,
    _prime_reader_url,
    check_credentials,
)
from scripts.preflight.context_docs import (  # noqa: F401
    _check_endstate_drift,
    _scan_provisional_contracts,
    check_data_quality_coverage,
    print_data_quality_health,
    read_context_files,
)
from scripts.preflight.env_git import (  # noqa: F401
    _get_recent_main_commits,
    _print_activate_hint,
    _print_recent_main_commits,
    check_main_freshness,
    check_venv,
    get_git_status,
    is_worktree,
)
from scripts.preflight.priority_queue import (  # noqa: F401
    _read_priority_queue_cache,
    _shape_priority_queue_rows,
    print_priority_queue,
    read_priority_queue,
)
from scripts.preflight.recs_cache import (  # noqa: F401
    _check_non_automatable_softcap,
    _count_recommendations_reader,
    _derive_decisions_max_updated,
    _get_latest_decision_ts,
    _tally_rec_counts,
)
from scripts.preflight.recs_signals_source import RecsSignalInputs, fetch_recs_signal_inputs  # noqa: F401
from scripts.preflight.summary import _format_preflight_summary  # noqa: F401
from scripts.session.preflight_report import report_path, write_report  # noqa: F401  (report_path: the name tests and tools read)
from scripts.sync.ops import _rebuild_local_cache as _sync_ops_pull  # noqa: F401  (kept for back-compat test patch targets)


def main(roadmap_detail: str = "slim") -> int:
    session_start = datetime.now(timezone.utc).isoformat()

    context_docs.print_data_quality_health()

    venv_ok = env_git.check_venv()
    if not venv_ok:
        print(f"CRITICAL: Wrong virtual environment. sys.executable={sys.executable}")
        print(f"Expected the venv at '{paths.current().project_root / '.venv'}'.")
        env_git._print_activate_hint()

    branch, uncommitted, stash_entries = env_git.get_git_status()

    # Phase A: run credential check and git freshness concurrently.
    # creds_status and main_freshness must be resolved before Phase B starts.
    # Each worker gets a copy of the caller's context, which names the project (use_project).
    with ThreadPoolExecutor(max_workers=2) as phase_a:
        fut_creds = phase_a.submit(copy_context().run, aws_infra.check_credentials)
        fut_freshness = phase_a.submit(copy_context().run, env_git.check_main_freshness)
        creds_result = fut_creds.result()
        main_freshness = fut_freshness.result()

    creds_status = aws_infra._handle_credentials_startup(creds_result)

    # Prime the DuckLake reader URL once so all subsequent named() calls skip SSM
    # (Decision 79 first-priority resolution). The remaining reader fan-out in Phase B
    # then hits the Lambda URL directly rather than re-resolving SSM on each call.
    aws_infra._prime_reader_url(creds_status)

    # Warm-up sync: pull the small ops tables (decisions, priority queue, execution plans) ONCE and hold the
    # rows in memory; Phase-B signals derive from them with no further reader calls. ops_recommendations is NOT
    # pulled (Decision 215): its inputs are the two bounded named-verb reads in fetch_recs_signal_inputs below.
    recommendation_sync: dict = {}
    warm_rows: dict[str, list[dict] | None] = {}
    warm_reader_ok: dict[str, bool] = {}

    if creds_status == "ok":
        try:
            from scripts.sync.ops import warm_sync  # noqa: PLC0415

            warm = warm_sync()
            recommendation_sync = warm.get("pulled", {})  # type: ignore[assignment]
            warm_rows = warm.get("rows", {})  # type: ignore[assignment]
            warm_reader_ok = warm.get("reader_ok", {})  # type: ignore[assignment]
            pulled = sum((warm.get("pulled") or {}).values())  # type: ignore[union-attr]
            if pulled:
                print(f"Ops sync: pulled {pulled} rows from the warehouse", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass  # sync is best-effort

    # Recs inputs: two bounded named-verb reads (Decision 215). signal_rows is a list, or None when the
    # reads failed or credentials are down (degrade loudly); Phase-B derivations never re-touch the reader.
    if creds_status == "ok":
        landed_followons = recs_cache._landed_followon_rec_ids()
        recs_inputs = fetch_recs_signal_inputs(followon_ids=landed_followons)
    else:
        landed_followons = None
        recs_inputs = RecsSignalInputs("unavailable", error="credentials unavailable")
    recs_rows_cache = recs_inputs.signal_rows
    pq_cache = warm_rows.get("ops_priority_queue") if warm_reader_ok.get("ops_priority_queue") else None
    dec_cache = warm_rows.get("ops_decisions") if warm_reader_ok.get("ops_decisions") else None

    # Everything below derives from the rows already in memory (Decision 215), so nothing but the sections runs in parallel.
    _rec_result = recs_cache._count_recommendations_reader(recs_inputs.tally)
    priority_queue_items = priority_queue.read_priority_queue(5, creds_status, pq_cache)
    recent_main_commits = env_git._get_recent_main_commits()
    budget_bypass_alert = alerts._check_budget_bypass_alert(recs_rows_cache)
    budget_breach_summary = alerts._check_budget_breach_summary(recs_rows_cache)

    recs_ok = recs_inputs.status == "ok" and isinstance(_rec_result, tuple)
    recs_read_status = "ok" if recs_ok else "reader_unreachable"
    open_recommendations = aging_recommendations = non_automatable_count = None
    if isinstance(_rec_result, tuple) and recs_ok:
        open_recommendations, aging_recommendations, non_automatable_count, _ = _rec_result

    own_sections = sections.collect(
        sections.Inputs(
            roadmap_detail=roadmap_detail,
            creds_status=creds_status,
            recs_rows=recs_rows_cache if recs_ok else None,
            recent_main_commits=recent_main_commits,
            latest_decision_ts=recs_cache._get_latest_decision_ts(dec_cache),
        )
    )

    priority_queue.print_priority_queue(priority_queue_items)
    env_git._print_recent_main_commits(recent_main_commits)

    # Scan provisional contracts inline (reads only local docs/contracts/ -- no creds, no ThreadPoolExecutor).
    # The default per-contract provider computes a deterministic days-since-first-production-invocation
    # metric from each contract's provisional_v0 date; production_invocations stays dormant (T2.36).
    provisional_contracts_due = context_docs._scan_provisional_contracts()

    print("\n--- Provisional contracts due ---")
    if provisional_contracts_due:
        for contract_id in provisional_contracts_due:
            print(f"  {contract_id}: re_ratification_trigger fired -- ratification review required")
    else:
        print("  (none)")
    print()

    # Reversal-conditions monitor (audit SEQ-02, Decision 133 follow-on): reads local
    # DECISIONS.md/DECISIONS_ARCHIVE.md only (no creds needed). Resilient -- never raises;
    # a malformed stanza surfaces loudly in the bucket without crashing preflight.
    decision_conditions_bucket = decision_conditions.preflight_bucket()
    decision_conditions.print_decision_conditions(decision_conditions_bucket)

    context = context_docs.read_context_files(open_recs_count=open_recommendations)

    report: dict = {
        "venv_ok": venv_ok,
        "branch": branch,
        "uncommitted_changes": uncommitted,
        "stash_entries": stash_entries,
        "main_freshness": main_freshness,
        "creds_status": creds_status,
        "open_recommendations": open_recommendations,
        "aging_recommendations": aging_recommendations,
        "non_automatable_recommendations": non_automatable_count,
        "priority_queue": priority_queue_items,
        "priority_queue_source": "ducklake_reader" if creds_status == "ok" else "cache",
        "recs_read_status": recs_read_status,
        "recs_read": recs_inputs.recs_read,
        "recent_main_commits": recent_main_commits,
        "friction_patterns": [],
        "recommendation_sync": recommendation_sync,
        "data_quality": context_docs.check_data_quality_coverage(),
        "context": context,
        "session_start": session_start,
    }

    report["provisional_contracts_due"] = provisional_contracts_due
    report["decision_conditions"] = decision_conditions_bucket
    report["emergent_north_star"] = emergent_north_star.preflight_bucket()
    report["awaiting_proof"] = awaiting_proof.preflight_bucket()
    report["non_automatable_softcap_breached"] = (
        recs_cache._check_non_automatable_softcap(non_automatable_count) if non_automatable_count is not None else None
    )
    # Ad-hoc /orient lane (audit PDB-01, B1-R4 + B4-O1): pure derivations over the bounded signal rows; null
    # (never []) when the rows are unavailable -- /orient's recs_read_status-keyed clause reads the null.
    report["followon_recs"] = recs_cache._derive_followon_recs(recs_rows_cache, landed=landed_followons)
    report["open_critical_recs"] = recs_cache._derive_open_critical_recs(recs_rows_cache)
    report["budget_bypass_alert"] = budget_bypass_alert
    summary.print_budget_bypass_alert(budget_bypass_alert)
    report["budget_breach_summary"] = budget_breach_summary
    summary.print_budget_breach_summary(budget_breach_summary)

    endstate_drift = context_docs._check_endstate_drift()
    report["endstate_drift"] = endstate_drift
    summary.print_endstate_drift_advisory(endstate_drift)

    # Fail-open prose-context advisory (Decision 110/62/59); never affects the exit code below.
    report["prose_context"] = prose_context.measure_prose_context()
    prose_context.print_prose_context_report(report["prose_context"])

    sections_ok = sections.add_to(report, own_sections)

    report_file = write_report(report)

    print(summary._format_preflight_summary(report, report_file))

    return 0 if venv_ok and sections_ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Pre-session environment and context check",
    )
    parser.add_argument(
        "--health",
        action="store_true",
        help=("Run only the data-quality health check and print the telemetry-store gauge. Exits 0."),
    )
    parser.add_argument(
        "--roadmap-detail",
        choices=["slim", "full"],
        default="slim",
        dest="roadmap_detail",
        help=(
            "How much of the roadmap state the report holds under platform_roadmap, where a section reports one: "
            "'slim' (default, used by /plan) or 'full' (used by /orient)."
        ),
    )
    args = parser.parse_args()

    if args.health:
        context_docs.print_data_quality_health()
        print(telemetry_health.format_gauge(telemetry_health.check_telemetry_health()))
        sys.exit(0)

    sys.exit(main(roadmap_detail=args.roadmap_detail))
