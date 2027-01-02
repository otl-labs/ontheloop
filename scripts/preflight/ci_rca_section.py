"""The CI root cause signals in this repository's preflight report (rec-8086). Loaded by _repository_sections.py.

Three sections: the open recs with their alerts, and two gauges that may file, update or close a rec of their own.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, cast

from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused, AwaitingProofRefused
from scripts.preflight import _common, ci_rca_gauges, ci_rca_signals, correlation
from scripts.preflight.recs_signals_source import ci_rca_open_total
from scripts.preflight.sections import Inputs
from src.common.ducklake_reader_client import DuckLakeReader

RECS_KEYS = (
    "ci_rca_recs",
    "ci_rca_open_total",
    "ci_rca_unresolved_recs",
    "ci_rca_likely_resolved_recs",
    "ci_rca_dispute_recs",
    "ci_rca_undetermined_recs",
    "ci_rca_undetermined_total",
    "ci_rca_liveness_alert",
    "forward_fix_recursion_alert",
)
GAUGE_KEYS = (
    "ci_rca_abstention_gauge",
    "ci_rca_probe_health_escalation",
    "ci_rca_escape_mode_gauge",
    "ci_rca_telemetry",
    "ci_rca_back_validation",
)
DEDUP_KEYS = ("dedup_effectiveness_gauge", "dedup_effectiveness_escalation")


def read_recs(inputs: Inputs) -> dict[str, Any]:
    """Unavailable is never an empty list or a zero (Decision 55): with no recs rows every field read from them is null."""
    rows = inputs.recs_rows
    recs = ci_rca_signals._fetch_ci_rca_recs(rows)
    undetermined = ci_rca_signals._fetch_ci_rca_undetermined_recs(rows)
    split: dict[str, Any] = {}
    if rows is not None:
        closed = ci_rca_signals._derive_ci_rca_closed(rows)
        split = correlation.correlate_ci_rca_with_main(recs or [], inputs.recent_main_commits, closed_ci_rca_recs=closed)
        split = ci_rca_signals.annotate_prior_deferrals(split)
    return {
        "ci_rca_recs": recs,
        "ci_rca_open_total": ci_rca_open_total(rows),
        "ci_rca_unresolved_recs": None if rows is None else split.get("unresolved") or [],
        "ci_rca_likely_resolved_recs": None if rows is None else split.get("likely_resolved") or [],
        "ci_rca_dispute_recs": ci_rca_signals._fetch_ci_rca_dispute_recs(rows),
        "ci_rca_undetermined_recs": None if rows is None else (undetermined or [])[:5],
        "ci_rca_undetermined_total": None if rows is None else len(undetermined or []),
        "ci_rca_liveness_alert": ci_rca_signals._check_ci_rca_liveness(inputs.creds_status, rows),
        "forward_fix_recursion_alert": _check_forward_fix_recursion(rows),
    }


def show_recs(values: dict[str, Any]) -> None:
    if values["ci_rca_unresolved_recs"] is None:
        print("\n--- CI-RCA signals UNAVAILABLE (reader unreachable) -- hard block at plan commitment ---\n")
    else:
        split = {"unresolved": values["ci_rca_unresolved_recs"], "likely_resolved": values["ci_rca_likely_resolved_recs"]}
        ci_rca_signals.print_ci_rca_recs(values["ci_rca_recs"] or [], correlation=split)
        ci_rca_signals.print_ci_rca_dispute_recs(values["ci_rca_dispute_recs"] or [])
        ci_rca_signals.print_ci_rca_undetermined_recs(
            values["ci_rca_undetermined_recs"], total=values["ci_rca_undetermined_total"]
        )
    print_ci_rca_liveness_alert(values["ci_rca_liveness_alert"])


def read_gauges(inputs: Inputs) -> dict[str, Any]:
    rows = inputs.recs_rows
    abstention = ci_rca_gauges._compute_ci_rca_abstention(rows)
    return {
        "ci_rca_abstention_gauge": abstention,
        "ci_rca_probe_health_escalation": _past_refused_close(
            ci_rca_gauges._escalate_ci_rca_probe_health, inputs.creds_status, rows, abstention
        ),
        "ci_rca_escape_mode_gauge": ci_rca_gauges._compute_ci_rca_escape_mode_abstention(rows),
        "ci_rca_telemetry": ci_rca_gauges._compute_ci_rca_telemetry(rows),
        "ci_rca_back_validation": ci_rca_gauges._derive_ci_rca_back_validation(rows),
    }


def show_gauges(values: dict[str, Any]) -> None:
    ci_rca_gauges.print_ci_rca_abstention_gauge(values["ci_rca_abstention_gauge"])
    ci_rca_gauges.print_ci_rca_escape_mode_abstention_gauge(values["ci_rca_escape_mode_gauge"])
    ci_rca_gauges.print_ci_rca_telemetry(values["ci_rca_telemetry"])
    ci_rca_gauges.print_ci_rca_back_validation(values["ci_rca_back_validation"])


def read_dedup(inputs: Inputs) -> dict[str, Any]:
    gauge = ci_rca_gauges._compute_dedup_effectiveness(inputs.recs_rows)
    escalation = _past_refused_close(ci_rca_gauges._escalate_dedup_effectiveness, inputs.creds_status, inputs.recs_rows, gauge)
    return {"dedup_effectiveness_gauge": gauge, "dedup_effectiveness_escalation": escalation}


def show_dedup(values: dict[str, Any]) -> None:
    ci_rca_gauges.print_dedup_effectiveness_gauge(values["dedup_effectiveness_gauge"])


def refused_closes(values: dict[str, Any]) -> list[str]:
    """The escalations among these values whose close update_rec's gate refused."""
    return [key for key, value in values.items() if key.endswith("_escalation") and (value or {}).get("action") == "refused"]


def _past_refused_close(escalate: Callable[..., dict[str, Any] | None], *args: Any) -> dict[str, Any] | None:
    """escalate(*args), with a close the gate refuses named and returned as action "refused"; preflight then exits 1. A close
    held for a post-merge proof is returned as "held", which leaves the exit code alone."""
    try:
        return escalate(*args)
    except AwaitingProofRefused as exc:
        print(f"held: {exc}", file=sys.stderr)
        return {"action": "held", "reason": str(exc)}
    except AcceptanceVerdictRefused as exc:
        print(f"REFUSED CLOSE {exc}", file=sys.stderr)
        return {"action": "refused", "reason": str(exc)}


def _derive_forward_fix_recursion(rows: list[dict], since_ts: str) -> list[dict]:
    """Client-side `forward_fix_recursion` verb: files with >=3 ci_rca recs since *since_ts*."""
    cutoff = _common._parse_ts_utc(since_ts)
    if cutoff is None:
        return []
    counts: dict[str, int] = {}
    for r in rows:
        if r.get("source") != "ci_rca":
            continue
        ts = _common._row_ts(r)
        if ts is None or ts <= cutoff:
            continue
        counts[r.get("file") or ""] = counts.get(r.get("file") or "", 0) + 1
    return [{"file": f, "cnt": c} for f, c in counts.items() if c >= 3]


def _check_forward_fix_recursion(cache_rows: object = _common._READER_SENTINEL) -> dict | None:
    """Return alert dict when >=3 ci-rca recs targeting the same file appear in the last 24h.

    cache_rows (neon-egress-reduction D4): a supplied row list is served via
    _derive_forward_fix_recursion (zero reader call); a supplied None -> degrade to None. Omitted
    (sentinel) -> reader path. Returns None when no recursion is detected or the warehouse is
    unreachable.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")

    if cache_rows is not _common._READER_SENTINEL:
        if cache_rows is None:
            return None
        rows = _derive_forward_fix_recursion(cache_rows, cutoff)  # type: ignore[arg-type]
    else:
        try:
            rows = cast(DuckLakeReader, _common._make_reader()).named("forward_fix_recursion", since_ts=cutoff)
        except Exception:  # noqa: BLE001
            return None

    if not rows:
        return None
    first = rows[0]
    try:
        count = int(first.get("cnt", 3))
    except (ValueError, TypeError):
        count = 3
    return {"file": first.get("file", ""), "count": count, "threshold": 3}


def print_ci_rca_liveness_alert(alert: dict | None) -> None:
    """Print the ci-rca-liveness alert (see ci_rca_signals._check_ci_rca_liveness).

    Fires when main CI has been red for over 30 minutes with no matching ci_rca rec filed --
    the counterpart to convergence.print_convergence_sensor_liveness_alert, but for ci-rca.yml's own
    liveness rather than convergence-health.yml's."""
    if alert is not None:
        print(
            f"CI-RCA liveness alert: main CI run {alert.get('run_url', '')} has been red for "
            f"{alert.get('elapsed_minutes', '')} minutes with no ci_rca rec filed -- "
            "dispatch ci-rca.yml or file one manually.",
            file=sys.stderr,
        )
