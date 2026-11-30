"""Pins persona-placement-rerun.yml (rec-5812): trigger, condition, closed permissions, credential-free main checkout."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from scripts.personas import placement_rerun

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "persona-placement-rerun.yml"
VERDICT = ROOT / ".github" / "workflows" / "persona-verdict.yml"
CHECKOUT_PIN = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
CONDITION = (
    "github.event.workflow_run.conclusion == 'failure' && github.event.workflow_run.head_branch == 'main' "
    "&& github.event.workflow_run.event == 'workflow_run' && github.event.workflow_run.run_attempt < 3"
)


def _doc(path: Path = WORKFLOW) -> dict[Any, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _job() -> dict[str, Any]:
    jobs = _doc()["jobs"]
    assert list(jobs) == ["rerun"]
    return jobs["rerun"]


def test_trigger_and_condition_are_pinned() -> None:
    doc = _doc()
    assert doc["name"] == "persona-placement-rerun"
    assert doc[True] == {"workflow_run": {"workflows": ["persona-verdict"], "types": ["completed"]}}
    assert (
        doc["run-name"]
        == "persona-placement-rerun ${{ github.event.workflow_run.id }} ${{ github.event.workflow_run.run_attempt }}"
    )
    assert _job()["if"] == "${{ " + CONDITION + " }}"
    assert _job()["runs-on"] == "ubuntu-latest" and _job()["timeout-minutes"] == 10
    assert _job()["concurrency"] == {
        "group": "persona-placement-rerun-${{ github.event.workflow_run.id }}",
        "cancel-in-progress": False,
    }


def test_permissions_are_closed_and_keyless() -> None:
    doc = _doc()
    job = _job()
    assert doc["permissions"] == {}
    assert job["permissions"] == {"actions": "write", "contents": "read", "pull-requests": "read"}
    assert "environment" not in job and "services" not in job and "container" not in job
    text = "\n".join(
        line.split(" #")[0] for line in WORKFLOW.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#")
    )
    assert "secrets." not in text and "id-token" not in text and "actions/cache" not in text


def test_main_checkout_without_credentials_and_env_only_event_fields() -> None:
    checkout, run = _job()["steps"]
    assert checkout["uses"].startswith(CHECKOUT_PIN)
    assert checkout["with"] == {"ref": "${{ github.sha }}", "path": "main", "persist-credentials": False}
    assert run["run"] == 'python3 -I "$GITHUB_WORKSPACE/main/scripts/personas/run.py" placement-rerun'
    assert run["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "PLACEMENT_RUN_ID": "${{ github.event.workflow_run.id }}",
        "PLACEMENT_RUN_ATTEMPT": "${{ github.event.workflow_run.run_attempt }}",
    }
    assert "${{" not in "".join(str(s.get("run", "")) for s in _job()["steps"])
    assert CHECKOUT_PIN in VERDICT.read_text(encoding="utf-8")


def test_persona_verdict_still_has_the_steps_the_verb_reads() -> None:
    jobs = _doc(VERDICT)["jobs"]
    for name, credential in placement_rerun.CREDENTIAL_STEPS.items():
        steps = [s.get("name") for s in jobs[name]["steps"]]
        assert placement_rerun.SELF_CHECK_STEP in steps and credential in steps
        assert steps.index(placement_rerun.SELF_CHECK_STEP) < steps.index(credential)
    assert re.search(
        r"run-name: persona-verdict \$\{\{ github.event.workflow_run.event \}\} "
        r"\$\{\{ github.event.workflow_run.head_sha \}\}",
        VERDICT.read_text(encoding="utf-8"),
    )
