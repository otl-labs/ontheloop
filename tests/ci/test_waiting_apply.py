"""A merged Terraform change that waits for its approval is not recorded as drift."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.ci.waiting_apply import unfinished_run_url

ROOT = Path(__file__).resolve().parents[2]


def _run(**over: str) -> dict[str, str]:
    return {"event": "push", "head_branch": "main", "status": "waiting", "html_url": "https://example.test/1"} | over


@pytest.mark.parametrize("status", ["waiting", "pending", "queued", "in_progress", "requested"])
def test_an_unfinished_run_on_main_is_named(status: str) -> None:
    assert unfinished_run_url(json.dumps({"workflow_runs": [_run(status=status)]})) == "https://example.test/1"


def test_the_oldest_of_several_is_named() -> None:
    runs = [_run(html_url="https://example.test/new"), _run(html_url="https://example.test/old")]
    assert unfinished_run_url(json.dumps({"workflow_runs": runs})) == "https://example.test/old"


@pytest.mark.parametrize(
    "listing",
    [
        "",
        "{}",
        "[]",
        '{"workflow_runs": null}',
        '{"workflow_runs": [{}]}',
        json.dumps({"workflow_runs": [_run(status="completed")]}),
        json.dumps({"workflow_runs": [_run(event="pull_request")]}),
        json.dumps({"workflow_runs": [_run(head_branch="other")]}),
    ],
)
def test_any_doubt_names_nothing(listing: str) -> None:
    assert unfinished_run_url(listing) == ""


def _handle_drift_body() -> str:
    doc = yaml.safe_load((ROOT / ".github/workflows/terraform-drift.yml").read_text(encoding="utf-8"))
    steps = doc["jobs"]["drift-detect"]["steps"]
    return next(s["run"] for s in steps if s.get("name", "").startswith("Handle drift"))


@pytest.mark.parametrize(
    ("verdict", "waiting", "writes"),
    [
        ("pending_codification", "https://x.test/1", False),
        ("pending_codification", "", True),
        ("out_of_band_drift", "https://x.test/1", True),
    ],
)
def test_only_a_waiting_unapplied_change_is_left_unrecorded(tmp_path: Path, verdict: str, waiting: str, writes: bool) -> None:
    """Runs the step's own body with stubbed tools; reaching the record read is what precedes every write."""
    for name, text in {
        "python3": f'#!/bin/bash\necho "{verdict}"\n',
        "aws": f'#!/bin/bash\ntouch "{tmp_path}/read"\necho denied >&2\nexit 1\n',
    }.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    (tmp_path / "terraform/personal").mkdir(parents=True)
    (tmp_path / "terraform/personal/tfplan.json").write_text("{}", encoding="utf-8")
    env = {"PATH": f"{tmp_path}{os.pathsep}/usr/bin:/bin", "RUNNER_TEMP": str(tmp_path), "WAITING_RUN": waiting}
    env |= {
        "PRIOR_STATUS": "green",
        "SERVER_URL": "s",
        "REPO": "r",
        "RUN_ID": "1",
        "CONVERGENCE_BUCKET": "b",
        "CONVERGENCE_KEY": "k",
    }
    done = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", _handle_drift_body()], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert (tmp_path / "read").exists() is writes, done.stdout + done.stderr
    assert (done.returncode == 0) is not writes


def test_the_drift_job_may_read_the_run_listing() -> None:
    """Without the grant GitHub refuses the listing, and every waiting change would be recorded."""
    doc = yaml.safe_load((ROOT / ".github/workflows/terraform-drift.yml").read_text(encoding="utf-8"))
    job = doc["jobs"]["drift-detect"]
    assert any("scripts.ci.waiting_apply" in str(step.get("run", "")) for step in job["steps"])
    assert job["permissions"]["actions"] == "read"
