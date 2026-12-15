"""rec-5358: no covered verdict job names the telemetry writer's host; the keyless sender sits outside the covered glob."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from scripts.convergence_health.sensor_liveness import cron_period_seconds

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
COVERED = sorted(WORKFLOWS.glob("persona-verdict*.yml"))
SENDER = WORKFLOWS / "persona-telemetry-send.yml"
HOST_FORM = re.compile(r"lambda-url|execute-api|on\.aws|telemetry_writer|telemetry-writer|telemetry/writer", re.IGNORECASE)
SENDER_MODULES = re.compile(
    r"scripts\.personas\.telemetry_send|scripts\.personas\.transcript_ingest|scripts\.telemetry_capture"
)


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _run_bodies(doc: dict[str, Any]) -> list[str]:
    return [str(s["run"]) for job in (doc.get("jobs") or {}).values() for s in job.get("steps") or [] if "run" in s]


def test_no_covered_job_lists_the_telemetry_writer_host() -> None:
    assert COVERED, "the covered glob matched no workflow"
    egress = yaml.safe_load((ROOT / "config" / "persona_verdict_egress.yaml").read_text(encoding="utf-8"))
    for workflow, jobs in egress["jobs"].items():
        for job, hosts in jobs.items():
            for host in hosts:
                assert not HOST_FORM.search(host) and not host.startswith("*"), f"{workflow}::{job} lists {host}"
    assert not any(HOST_FORM.search(str(h)) for h in egress.get("wildcard_residuals") or [])
    for path in COVERED:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"telemetry_writer_url|DUCKLAKE_TELEMETRY_WRITER", text), path.name
        for body in _run_bodies(_load(path)):
            assert not HOST_FORM.search(body), path.name


def test_the_sender_sits_outside_the_covered_glob_and_holds_no_key() -> None:
    assert SENDER not in COVERED
    text = SENDER.read_text(encoding="utf-8")
    doc = _load(SENDER)
    job = doc["jobs"]["send"]
    assert job["permissions"] == {"contents": "read", "actions": "read", "id-token": "write"}
    assert "environment" not in job and doc["permissions"] == {"contents": "read"}
    assert set(re.findall(r"secrets\.([A-Z_]+)", text)) == {"AWS_ACCOUNT_ID", "AWS_ROLE_ID_ACCOUNT_PART"}
    assert "agent-platform-github-ci-branch" in text and "harden-runner" not in text
    assert "otl-workflow-dispatcher" not in job["if"] and "refs/heads/main" in job["if"]
    cron = doc[True]["schedule"][0]["cron"]
    assert cron_period_seconds(cron) == 3600
    steps = job["steps"]
    mask = next(i for i, s in enumerate(steps) if "::add-mask::" in str(s.get("run", "")))
    send = next(i for i, s in enumerate(steps) if "telemetry_send" in str(s.get("run", "")))
    assert mask < send and steps[-1]["if"] == "always()"
    restore = next(i for i, s in enumerate(steps) if s.get("id") == "restore-ingest-cursor")
    aws = next(i for i, s in enumerate(steps) if "configure-aws-credentials" in str(s.get("uses", "")))
    ingest = next(i for i, s in enumerate(steps) if "transcript_ingest" in str(s.get("run", "")))
    ingest_save = next(
        i
        for i, s in enumerate(steps)
        if s.get("with", {}).get("path") == ".persona-transcript-ingest/cursor.json" and i > ingest
    )
    gate = "steps.restore-ingest-cursor.outcome == 'success'"
    assert restore < aws and "if" not in steps[restore]
    assert gate in steps[ingest]["if"] and gate in steps[ingest_save]["if"] and "always()" in steps[ingest_save]["if"]
    assert max(mask, send) < ingest < ingest_save < len(steps) - 1
    for step in steps:
        uses = str(step.get("uses", ""))
        assert not uses or uses.startswith("./") or re.search(r"@[0-9a-f]{40}$", uses)
    for path in COVERED:
        for body in _run_bodies(_load(path)):
            assert not SENDER_MODULES.search(body), path.name
