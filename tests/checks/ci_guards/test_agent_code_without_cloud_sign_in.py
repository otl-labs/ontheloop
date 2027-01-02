"""A job that runs the test suite or the full checks can mint no identity token (rec-8146)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[3]
_RUNS_TESTS = re.compile(
    r"(?<![\w.-])(?:pytest|pre-commit|pre_commit)(?![\w.=:/-])|scripts[./]validate(?:\.py)?\b(?!\s+--terraform-only)"
)
# dedup-probe writes an acceptance command into a probe rec's text and never runs it.
_NAMES_A_TEST_COMMAND = ["dedup-probe.yml::probe"]


def _workflows() -> dict[str, dict[str, Any]]:
    paths = sorted((_ROOT / ".github" / "workflows").glob("*.y*ml"))
    assert paths
    return {p.name: yaml.safe_load(p.read_text(encoding="utf-8")) for p in paths}


def _text(steps: list[dict[str, Any]], depth: int = 0) -> str:
    assert depth < 10
    parts = []
    for step in steps:
        parts.append(str(step.get("run", "")) + "\n")
        uses = str(step.get("uses", ""))
        if "/.github/actions/" in uses:
            folder = _ROOT / ".github" / "actions" / uses.split("/.github/actions/")[1]
            action = yaml.safe_load((folder / "action.yml").read_text(encoding="utf-8"))
            parts.append(_text(action["runs"].get("steps", []), depth + 1))
            parts += [p.read_text(encoding="utf-8") for p in sorted(folder.rglob("*.sh"))]
    return "".join(parts)


def _may_mint(workflow: dict[str, Any], job: dict[str, Any]) -> bool:
    permissions = job.get("permissions", workflow.get("permissions"))
    return permissions == "write-all" or (isinstance(permissions, dict) and permissions.get("id-token") == "write")


def _offenders(workflows: dict[str, dict[str, Any]]) -> list[str]:
    return [
        f"{name}::{job_id}"
        for name, workflow in workflows.items()
        for job_id, job in workflow["jobs"].items()
        if _may_mint(workflow, job) and _RUNS_TESTS.search(_text(job.get("steps", [])))
    ]


def test_no_job_that_runs_the_tests_can_sign_in() -> None:
    assert _offenders(_workflows()) == _NAMES_A_TEST_COMMAND


@pytest.mark.parametrize("name, job", [("ci.yml", "main-validate"), ("main-canary.yml", "canary")])
def test_the_full_runs_are_seen_as_running_the_tests(name: str, job: str) -> None:
    workflow = _workflows()[name]
    workflow["jobs"][job]["permissions"]["id-token"] = "write"
    assert _offenders({name: workflow}) == [f"{name}::{job}"]


@pytest.mark.parametrize(
    "run",
    [
        "python -m pytest -q",
        "pytest tests",
        "x && pre-commit run",
        "python -m pre_commit run",
        ".venv/bin/pytest -q",
        "x=$(pytest -q)",
        "FOO=1 timeout 60 pytest",
        "if pytest; then :; fi",
        "python scripts/validate.py --pre",
        "python -m scripts.validate",
    ],
)
@pytest.mark.parametrize("top", [{"permissions": {"id-token": "write"}}, {"permissions": "write-all"}])
def test_each_form_is_an_offender(run: str, top: dict[str, Any]) -> None:
    assert _offenders({"w": {**top, "jobs": {"j": {"steps": [{"run": run}]}}}}) == ["w::j"]


def test_the_live_data_checks_have_a_signed_in_job_of_their_own() -> None:
    workflow = _workflows()["main-canary.yml"]
    job = workflow["jobs"]["live-data-checks"]
    assert _may_mint(workflow, job)
    assert any(str(s.get("uses", "")).startswith("aws-actions/configure-aws-credentials@") for s in job["steps"])
    assert "scripts.data_quality_runner" in _text(job["steps"])
    assert not [s for s in job["steps"] if "cache" in str(s.get("uses", "")) or s.get("continue-on-error")]
    assert not any("cache" in (s.get("with") or {}) for s in job["steps"])
    taxonomy = yaml.safe_load((_ROOT / "ontheloop" / "ci_rca" / "taxonomy.yaml").read_text(encoding="utf-8"))
    assert job["steps"][-1]["name"] in taxonomy["step_name_to_category"]
