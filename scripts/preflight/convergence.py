"""The convergence record in this repository's preflight report (rec-8085). Loaded by _repository_sections.py."""

from __future__ import annotations

import sys
from typing import Any

from scripts.preflight import aws_infra, ci_rca_signals
from scripts.preflight.sections import Inputs


def read_state(inputs: Inputs) -> dict[str, Any]:
    """The section's four keys: the record's pending state and health, and the two alerts.

    The sensor alert needs creds_status and the gap alert recs_rows, the only inputs read here; either is null without them.
    """
    pending, health = check_terraform_pending()
    return {
        "terraform_pending": pending,
        "convergence_health": health,
        "convergence_sensor_liveness_alert": ci_rca_signals._check_convergence_sensor_liveness(inputs.creds_status),
        "convergence_rca_gap_alert": ci_rca_signals._check_convergence_rca_gap(health, inputs.recs_rows),
    }


def show(values: dict[str, Any]) -> None:
    """Print the two alerts of read_state to stderr; an alert that is null prints nothing."""
    print_convergence_sensor_liveness_alert(values["convergence_sensor_liveness_alert"])
    print_convergence_rca_gap_alert(values["convergence_rca_gap_alert"])


def check_terraform_pending() -> tuple[bool | None, dict | None]:
    """Read the sandbox convergence record and derive pending-change state.

    Replaces the retired ``terraform -chdir=terraform plan`` invocation (CD.21:
    the terraform/ root is no longer applied; the personal/ sandbox root is
    managed by the CD pipeline). The convergence record at
    convergence/personal/sandbox.json is the authoritative truth for the
    applied-vs-code delta.

    Returns a tuple (pending, convergence_health) where:
      - pending: bool | None
          True  = record is red or unapplied_backlog > 0 (changes pending)
          False = record is green with no backlog
          None  = unavailable (S3 read failed / no credentials)
      - convergence_health: dict | None
          Sub-object surfaced in the preflight report:
          {status, red_age_hours, unapplied_backlog, stuck_approvals, severity}
          or None when the record cannot be fetched.
    """
    try:
        from scripts.convergence_health import (  # noqa: PLC0415
            assess_health,
            derive_red_since,
            find_stuck_gated_approvals,
            read_convergence_record,
        )

        record = read_convergence_record(aws_infra.s3_client())
        stuck = find_stuck_gated_approvals()
        verdict = assess_health(record, stuck_approvals=stuck)

        health: dict = {
            "status": verdict.status,
            "red_age_hours": verdict.red_age_hours,
            "unapplied_backlog": verdict.unapplied_backlog,
            "stuck_approvals": len(verdict.stuck_approvals),
            "severity": verdict.severity,
        }

        # PLAN-gated-apply-rca-trigger: carry the record's identity fields so
        # _check_convergence_rca_gap can match on the red episode's start
        # TIMESTAMP (ci_rca recs carry no commit_sha field) while still
        # surfacing commit_sha to the operator in the alert payload. Reuses
        # convergence_health.derive_red_since (the SAME fallback logic
        # red_age_hours() itself is computed from) rather than re-deriving it.
        if record and verdict.status == "red":
            health["commit_sha"] = record.get("commit_sha", "")
            health["run_url"] = record.get("run_url", "")
            health["red_since"] = derive_red_since(record).strftime("%Y-%m-%dT%H:%M:%SZ")

        if verdict.status == "unknown":
            pending = None
        elif verdict.status == "red" or verdict.unapplied_backlog > 0:
            pending = True
        else:
            pending = False

        return pending, health

    except Exception:  # noqa: BLE001
        return None, None


def print_convergence_rca_gap_alert(alert: dict | None) -> None:
    """Print the convergence-RCA-gap alert (see ci_rca_signals._check_convergence_rca_gap)."""
    if alert is not None:
        print(
            f"Convergence RCA gap alert: record red {alert['red_age_hours']}h "
            f"(commit {alert.get('commit_sha', '')[:8]}) with no matching ci_rca rec filed "
            "since the red episode began -- file one manually or dispatch ci-rca.yml.",
            file=sys.stderr,
        )


def print_convergence_sensor_liveness_alert(alert: dict | None) -> None:
    """Print the convergence-sensor-liveness alert (see
    ci_rca_signals._check_convergence_sensor_liveness). Distinct from
    print_convergence_rca_gap_alert -- this fires on the WORKFLOW's own conclusion, independent of
    the convergence record's colour, closing the blind spot where a dead sensor looks healthy
    because the record it never reached stays green."""
    if alert is not None:
        print(
            f"Convergence sensor liveness alert: latest convergence-health.yml run concluded "
            f"'{alert.get('conclusion', '')}' (not success) -- {alert.get('run_url', '')}. "
            "A dead sensor can look healthy if the convergence record stays green while only the "
            "workflow itself fails; investigate the run log.",
            file=sys.stderr,
        )
