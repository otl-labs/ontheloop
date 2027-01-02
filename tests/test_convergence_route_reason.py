"""Who sent an apply for approval: the pending_gated.route_reason key (rec-5220, Decision 265)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.ci.convergence_classify import ROUTE_REASON_GUARD, ROUTE_REASON_REVISE, pending_route_reason

ACTION_DIR = Path(".github/actions/write-convergence-record")
TAXONOMY = Path("docs/contracts/environment-taxonomy.yaml")
WORKFLOW = Path(".github/workflows/terraform-apply-sandbox.yml")
BASH = ("bash", "--noprofile", "--norc", "-e", "-o", "pipefail")
AWS_STUB = """#!/usr/bin/env bash
store="$STUB_DIR/object"
if [ "$3" = "-" ]; then
  [ "${STUB_FAIL_WRITE:-}" = "1" ] && exit 1
  if [ -n "${STUB_CORRUPT:-}" ]; then cat > /dev/null; printf '%s' "$STUB_CORRUPT" > "$store"; else cat > "$store"; fi
  [ -n "${STUB_DRIFT_TICK:-}" ] && sed -i 's/"pending_gated": {/&"drift_flagged_at": "t", /' "$store"
  exit 0
fi
cat "$store" 2>/dev/null
"""


def _drive(tmp_path: Path, existing: str | None, **extra: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    body = yaml.safe_load((ACTION_DIR / "action.yml").read_text(encoding="utf-8"))["runs"]["steps"][0]["run"]
    script = tmp_path / "body.sh"
    script.write_text(body, encoding="utf-8")
    aws = tmp_path / "aws"
    aws.write_text(AWS_STUB, encoding="utf-8")
    aws.chmod(aws.stat().st_mode | stat.S_IXUSR)
    store = tmp_path / "object"
    if existing is not None:
        store.write_text(existing, encoding="utf-8")
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "STUB_DIR": str(tmp_path),
        "GITHUB_ACTION_PATH": str(ACTION_DIR.resolve()),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "REFUSED": "false",
        "STILL_ACTIONABLE": "true",
        "ROUTED": "true",
        "PRE_APPLY_FAILURE": "false",
        "REVIEW_OUTCOME": "",
        "REVIEW_STEP_OUTCOME": "",
        "APPLY_OUTCOME": "skipped",
        "SHA": "abc",
        "CONVERGENCE_BUCKET": "b",
        "CONVERGENCE_KEY": "k",
        "RUN_ID": "1",
        "SERVER_URL": "https://example.invalid",
        "REPO": "o/r",
        "EVENT_NAME": "push",
    }
    env.update(extra)
    res = subprocess.run([*BASH, str(script)], env=env, capture_output=True, text=True, encoding="utf-8", check=False)
    return res, store


def _record(store: Path) -> dict[str, Any]:
    return json.loads(store.read_text(encoding="utf-8"))


def test_revise_route_records_reviewer_revise(tmp_path: Path) -> None:
    existing = json.dumps({"status": "red", "commit_sha": "old", "infra_error": {"x": 1}})
    res, store = _drive(tmp_path, existing, REVIEW_OUTCOME="revise", REVIEW_STEP_OUTCOME="success")
    assert res.returncode == 0, res.stdout + res.stderr
    record = _record(store)
    marker = record["pending_gated"]
    assert marker["route_reason"] == ROUTE_REASON_REVISE
    assert (marker["commit_sha"], marker["run_url"]) == ("abc", "https://example.invalid/o/r/actions/runs/1")
    assert (record["status"], record["commit_sha"], record["infra_error"]) == ("red", "old", {"x": 1})
    assert "plan reviewer" in res.stdout and "deterministic guard" not in res.stdout
    line = next(row for row in res.stdout.splitlines() if row.startswith("Wrote pending_gated marker"))
    assert '"route_reason": "reviewer_revise"' in line
    assert "plan reviewer" in (tmp_path / "summary").read_text(encoding="utf-8")


@pytest.mark.parametrize("review_outcome", ["", "proceed", "starved"])
def test_any_other_route_records_guard(tmp_path: Path, review_outcome: str) -> None:
    res, store = _drive(tmp_path, None, REVIEW_OUTCOME=review_outcome)
    assert res.returncode == 0, res.stdout + res.stderr
    record = _record(store)
    assert record["status"] == "green"
    assert record["pending_gated"]["route_reason"] == ROUTE_REASON_GUARD
    assert "deterministic guard" in res.stdout
    assert "deterministic guard" in (tmp_path / "summary").read_text(encoding="utf-8")


def test_infra_error_marker_keeps_status_and_other_fields(tmp_path: Path) -> None:
    existing = json.dumps({"status": "red", "commit_sha": "old", "pending_gated": {"route_reason": "guard"}})
    res, store = _drive(tmp_path, existing, ROUTED="false", PRE_APPLY_FAILURE="true", FAILED_STEP="tf_init")
    assert res.returncode == 0, res.stdout + res.stderr
    record = _record(store)
    marker = record["infra_error"]
    assert (marker["failed_step"], marker["commit_sha"]) == ("tf_init", "abc") and "route_reason" not in marker
    assert (record["status"], record["commit_sha"], record["pending_gated"]) == ("red", "old", {"route_reason": "guard"})
    assert not (tmp_path / "summary").exists()


def test_both_marker_branches_of_the_action_call_the_shared_script() -> None:
    body = yaml.safe_load((ACTION_DIR / "action.yml").read_text(encoding="utf-8"))["runs"]["steps"][0]["run"]
    call = 'if ! bash "$GITHUB_ACTION_PATH/merge_status_marker.sh" {}; then exit 1; fi'
    routed = body.index('if [ "$ROUTED" = "true" ]')
    pre_apply = body.index('if [ "$PRE_APPLY_FAILURE" = "true" ]')
    starved = body.index('if [ "$REVIEW_OUTCOME" = "starved" ]')
    assert call.format("pending_gated") in body[routed:pre_apply] and call.format("infra_error") in body[pre_apply:starved]
    assert "aws s3" not in body[routed:starved]


def test_an_unknown_marker_writes_nothing(tmp_path: Path) -> None:
    script = ACTION_DIR / "merge_status_marker.sh"
    env = {"PATH": os.environ["PATH"], "STUB_DIR": str(tmp_path)}
    res = subprocess.run([*BASH, str(script), "nope"], env=env, capture_output=True, text=True, encoding="utf-8", check=False)
    assert res.returncode == 1 and "unknown marker" in res.stdout


@pytest.mark.parametrize("branch", [{"ROUTED": "true"}, {"ROUTED": "false", "PRE_APPLY_FAILURE": "true"}])
@pytest.mark.parametrize(
    "existing,fault",
    [
        ('{"status": "green"}', {"STUB_FAIL_WRITE": "1"}),
        ('{"status": "green"}', {"STUB_CORRUPT": '{"status": "red"}'}),
        ('{"status": "green"}', {"STUB_CORRUPT": '{"status": "green"}'}),
        ("[not json", {}),
    ],
)
def test_a_marker_that_did_not_land_fails_the_step(
    tmp_path: Path, branch: dict[str, str], existing: str, fault: dict[str, str]
) -> None:
    res, _ = _drive(tmp_path, existing, **branch, **fault)
    assert res.returncode == 1
    assert "CONVERGENCE_WRITE_VERIFY" in res.stdout


def test_a_drift_tick_between_write_and_read_back_is_not_a_failure(tmp_path: Path) -> None:
    res, store = _drive(tmp_path, None, STUB_DRIFT_TICK="1")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _record(store)["pending_gated"]["drift_flagged_at"] == "t"


def test_the_recorded_value_is_the_one_readers_and_the_contract_name(tmp_path: Path) -> None:
    _, store = _drive(tmp_path, None, REVIEW_OUTCOME="revise")
    assert pending_route_reason(store.read_text(encoding="utf-8")) == ROUTE_REASON_REVISE
    row = yaml.safe_load(TAXONOMY.read_text(encoding="utf-8"))["convergence_marker_vocabulary"]["pending_gated"]
    assert set(row["route_reason"]["values"]) == {ROUTE_REASON_GUARD, ROUTE_REASON_REVISE}


def test_the_approved_job_sends_no_route_to_the_wake_or_the_record() -> None:
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["gated-apply"]["steps"]
    wake = next(step for step in steps if "apply_wake" in str(step.get("run", "")))
    assert "ROUTE_REASON" not in wake["env"]
    writer = next(step for step in steps if step.get("id") == "record_write")
    assert "routed" not in writer["with"] and "review-outcome" not in writer["with"]
