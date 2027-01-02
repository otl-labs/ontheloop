"""CD-convergence health sensor (CD.35 Wave 6 / T2.35).

Reads convergence/personal/sandbox.json from S3, derives red_since and
red_age_hours, counts merged terraform/personal/ commits since the record's
commit_sha, and queries GitHub Actions for stuck gated-apply approvals.

Provides an idempotent escalation path: files OR updates a single
tf_convergence_stale rec per red-episode via scripts.ops_data_portal
(file_rec / update_rec). Never writes the convergence record; never runs
terraform apply; never dispatches terraform-apply-sandbox.

All external dependencies (S3 client, git runner, GitHub API caller, portal
caller) are injected so unit tests can mock them without live AWS.

This package is a behaviour-preserving decomposition of the former single-file
convergence_health monolith (Decision 128 / PLAN-convergence-health-sloc-decompose-guardrails):
every submodule stays under the 500-SLOC budget.
This __init__.py is the facade -- it re-exports the full prior public surface
(plus test-patched private symbols) so `from scripts.convergence_health import
X` and existing call/patch sites keep resolving unchanged.

  record.py        -- convergence-record read + time/backlog helpers.
  approvals.py     -- GitHub-Actions stuck-approval / Reconcile signal helpers.
  assess.py        -- HealthVerdict + assess_health.
  escalate.py      -- idempotent tf_convergence_stale file/update/close.
  code_drift.py    -- DuckLake + prod-class code-drift alarms.
  budget_ingest.py -- CI fast-tier budget-block warehouse ingester (rec-3288).
  non_test_growth.py -- warns when the non-test half of the fast tier has grown, at usual machine speed (rec-8000).
  budget_episode.py -- one budget episode, identified by GitHub; leaves out fork runs (rec-6867).
  sensor_liveness.py -- scheduled-loop liveness backstop (audit finding LSA-02).
  __main__.py      -- CLI dispatch (python -m scripts.convergence_health).
"""

from __future__ import annotations

from scripts.convergence_health.__main__ import (
    main,
    main_budget_ingest,
    main_ducklake_drift,
    main_liveness_probe,
    main_prod_drift,
    main_sensor_liveness,
)
from scripts.convergence_health.approvals import (
    STUCK_APPROVAL_THRESHOLD_HOURS,
    _make_github_caller,
    diagnose_stuck_approvals,
    filter_stuck_runs,
    find_reconcile_runs_since,
    find_stuck_gated_approvals,
    find_unfinished_apply,
    has_in_flight_reconcile_for_episode,
)
from scripts.convergence_health.assess import (
    RED_AGE_THRESHOLD_HOURS,
    STALE_GREEN_BACKLOG_THRESHOLD_HOURS,
    HealthVerdict,
    assess_health,
    escalation_action,
)
from scripts.convergence_health.budget_ingest import (
    ARTIFACT_NAME,
    INGESTED_OUTCOMES,
    MANIFEST_MEMBER,
    collect_budget_episodes,
    extract_budget_block,
    ingest_budget_breaches,
)
from scripts.convergence_health.code_drift import (
    DUCKLAKE_SOURCE_PATHSPECS,
    PROD_SOURCE_PATHSPECS,
    detect_ducklake_code_drift,
    detect_prod_code_drift,
)
from scripts.convergence_health.escalate import (
    _RESOLUTION_PERSISTENTLY_RED,
    _RESOLUTION_STALE_GREEN_BACKLOG,
    _RESOLUTION_STUCK_APPROVAL,
    _TITLE_PERSISTENTLY_RED,
    _TITLE_STALE_GREEN_BACKLOG,
    _TITLE_STUCK_APPROVAL,
    escalate,
)
from scripts.convergence_health.record import (
    CONVERGENCE_BUCKET,
    CONVERGENCE_KEY,
    _parse_utc,
    count_unapplied_tf_commits,
    derive_red_since,
    read_convergence_record,
    read_infra_error_marker,
    record_age_hours,
    red_age_hours,
)
from scripts.convergence_health.sensor_liveness import (
    FLEET_COLLAPSE_MIN_STALE,
    cron_period_seconds,
    derive_scheduled_peers,
    detect_stale_loops,
    fleet_threshold_seconds,
    peers_from_workflow_docs,
    stale_peers_for_probe,
    staleness_threshold_seconds,
)

__all__ = [
    "ARTIFACT_NAME",
    "CONVERGENCE_BUCKET",
    "CONVERGENCE_KEY",
    "FLEET_COLLAPSE_MIN_STALE",
    "INGESTED_OUTCOMES",
    "MANIFEST_MEMBER",
    "RED_AGE_THRESHOLD_HOURS",
    "STALE_GREEN_BACKLOG_THRESHOLD_HOURS",
    "STUCK_APPROVAL_THRESHOLD_HOURS",
    "DUCKLAKE_SOURCE_PATHSPECS",
    "PROD_SOURCE_PATHSPECS",
    "HealthVerdict",
    "_RESOLUTION_PERSISTENTLY_RED",
    "_RESOLUTION_STALE_GREEN_BACKLOG",
    "_RESOLUTION_STUCK_APPROVAL",
    "_TITLE_PERSISTENTLY_RED",
    "_TITLE_STALE_GREEN_BACKLOG",
    "_TITLE_STUCK_APPROVAL",
    "_make_github_caller",
    "_parse_utc",
    "assess_health",
    "collect_budget_episodes",
    "count_unapplied_tf_commits",
    "cron_period_seconds",
    "derive_red_since",
    "derive_scheduled_peers",
    "detect_ducklake_code_drift",
    "detect_prod_code_drift",
    "detect_stale_loops",
    "diagnose_stuck_approvals",
    "escalate",
    "escalation_action",
    "extract_budget_block",
    "filter_stuck_runs",
    "fleet_threshold_seconds",
    "find_reconcile_runs_since",
    "find_stuck_gated_approvals",
    "find_unfinished_apply",
    "has_in_flight_reconcile_for_episode",
    "ingest_budget_breaches",
    "main",
    "main_budget_ingest",
    "main_ducklake_drift",
    "main_liveness_probe",
    "main_prod_drift",
    "main_sensor_liveness",
    "peers_from_workflow_docs",
    "read_convergence_record",
    "read_infra_error_marker",
    "record_age_hours",
    "red_age_hours",
    "stale_peers_for_probe",
    "staleness_threshold_seconds",
]
