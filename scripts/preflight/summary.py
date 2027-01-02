"""Stdout presentation for session_preflight: the terse one-line summary plus the small set of
alert print blocks that render a computed alert dict to stderr.

Relocated out of scripts/session/preflight.py (PLAN-convergence-health-prod-drift-red) to create
SLOC headroom for the convergence-sensor-liveness wiring -- preflight.py was at 498 effective
lines against the hard 500 gate. Deliberately NOT folded into scripts/preflight/alerts.py: that
module's docstring scopes it to "Recurrence and bypass alert concern" and every one of its seven
functions is a pure derivation that prints nothing -- mixing presentation into it would blur that
boundary. This module holds ONLY presentation (prints); every alert dict it renders is computed
elsewhere (alerts.py) and passed in.
"""

from __future__ import annotations

import sys
from pathlib import Path


def refused_closes(report: dict) -> list[str]:
    """The report keys of the sections' escalations whose close update_rec's gate refused in this run."""
    return (report.get("repository_sections") or {}).get("refused_closes") or []


def print_budget_bypass_alert(alert: dict | None) -> None:
    """Print the fast-tier budget-bypass alert (see alerts._check_budget_bypass_alert)."""
    if alert is not None:
        print(
            f"Budget bypass alert: {alert['count']} --ignore-budget invocations in the last 7 days."
            " Repeated bypass indicates fast-tier drift -- consider a planning session to revisit the budget.",
            file=sys.stderr,
        )


def print_budget_breach_summary(summary: dict | None) -> None:
    """Print the fast-tier budget-breach summary (see alerts._check_budget_breach_summary)."""
    if summary is not None:
        dominant_breach_phase = max(summary["by_phase"], key=summary["by_phase"].get)
        print(
            f"Budget breach summary: {summary['count']} fast-tier budget breach(es) in the last "
            f"7 days (dominant phase: {dominant_breach_phase}).",
            file=sys.stderr,
        )


def _format_preflight_summary(report: dict, report_path: Path) -> str:
    """One-line summary for stdout. The full JSON is on disk -- duplicating it here
    forces every consuming agent to pay ~12-15k tokens for a payload already
    available via file read."""
    mf = report.get("main_freshness", {}) or {}
    behind = mf.get("commits_behind", "?")
    ahead = mf.get("commits_ahead", "?")
    recs_status = report.get("recs_read_status", "ok")
    recs_status_suffix = "" if recs_status == "ok" else f" [DEGRADED: recs_read_status={recs_status}]"
    unresolved_recs = report.get("ci_rca_unresolved_recs")
    if "ci_rca_unresolved_recs" not in report and recs_status == "ok":
        recs_summary = (
            f"open_recs={report.get('open_recommendations')} non_automatable={report.get('non_automatable_recommendations')}"
        )
    elif recs_status != "ok" or unresolved_recs is None:
        recs_summary = "open_recs=UNAVAILABLE non_automatable=UNAVAILABLE ci_rca=UNAVAILABLE"
    else:
        ci_rca_unresolved = len(unresolved_recs)
        ci_rca_likely = len(report.get("ci_rca_likely_resolved_recs") or [])
        if ci_rca_unresolved or ci_rca_likely:
            ci_rca_summary = f"ci_rca_unresolved={ci_rca_unresolved} ci_rca_likely_resolved={ci_rca_likely}"
        else:
            ci_rca_summary = "ci_rca=0"
        recs_summary = (
            f"open_recs={report.get('open_recommendations')} "
            f"non_automatable={report.get('non_automatable_recommendations')} "
            f"{ci_rca_summary} ci_rca_open_total={report.get('ci_rca_open_total')}"
        )
    convergence_rca_gap = report.get("convergence_rca_gap_alert")
    convergence_rca_gap_suffix = (
        f" convergence_rca_gap_alert=red_{convergence_rca_gap['red_age_hours']}h" if convergence_rca_gap else ""
    )
    sensor_liveness = report.get("convergence_sensor_liveness_alert")
    sensor_liveness_suffix = f" convergence_sensor_liveness_alert={sensor_liveness['conclusion']}" if sensor_liveness else ""
    refused = refused_closes(report)
    refused_suffix = f" refused_closes={','.join(refused)}" if refused else ""
    return (
        f"Preflight OK -> {report_path}\n"
        f"  venv={report.get('venv_ok')} creds={report.get('creds_status')} "
        f"branch={report.get('branch')} main=({behind} behind, {ahead} ahead)\n"
        f"  {recs_summary}{recs_status_suffix}{convergence_rca_gap_suffix}{sensor_liveness_suffix}{refused_suffix}\n"
        f"  Read the report file for full constraint detail."
    )
