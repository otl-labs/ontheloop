"""A merged change whose apply run waits or works files nothing, in the predicate and through the sensor's own entry point."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from scripts.convergence_health import HealthVerdict, escalate, main

PACKAGE = "scripts.convergence_health"


def test_a_backlog_whose_apply_waits_files_nothing() -> None:
    """The same stale backlog with no apply run still files."""
    stale: dict[str, Any] = {"status": "green", "red_age_hours": 0.0, "severity": "none", "record_age_hours": 12.0}
    for waits, action in ((True, "none"), (False, "file")):
        verdict = HealthVerdict(**stale, unapplied_backlog=1, apply_unfinished=waits)
        assert escalate(verdict, portal_caller=lambda *call: "rec-902", open_recs=[])["action"] == action


@pytest.mark.parametrize(("status", "severity"), [("waiting", "none"), ("in_progress", "none"), ("completed", "high")])
def test_the_hourly_check_asks_for_the_apply_run_itself(monkeypatch: pytest.MonkeyPatch, status: str, severity: str) -> None:
    """main() names no lookup, so a default that asked nobody would leave every case at "high"."""
    now = datetime.now(timezone.utc)
    run = {"event": "push", "head_branch": "main", "status": status, "html_url": "u", "created_at": now.isoformat()}
    record = {"status": "green", "commit_sha": "abc123", "timestamp": (now - timedelta(hours=5)).isoformat()}
    monkeypatch.setitem(sys.modules, "boto3", MagicMock())
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.delenv("CONVERGENCE_HEALTH_DIAGNOSE", raising=False)
    with (
        patch(f"{PACKAGE}.__main__.read_convergence_record", return_value=record),
        patch(f"{PACKAGE}.assess.count_unapplied_tf_commits", return_value=1),
        patch(f"{PACKAGE}.approvals._make_github_caller", return_value=lambda url: {"workflow_runs": [run]}),
        patch(f"{PACKAGE}.__main__.escalate", return_value={}) as filed,
    ):
        assert main() == 0
    verdict = filed.call_args.args[0]
    assert (verdict.unapplied_backlog, verdict.stuck_approvals, verdict.severity) == (1, [], severity)
