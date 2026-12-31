"""Tests for scripts/verify_ci_workflow/_blocking.py: the ci.yml validate jobs keep one fixed shape."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import pytest

from scripts.checks.ci_guards.validate_ci_workflow_guards import validate_ci_workflow_guards
from scripts.verify_ci_workflow import _check_validate_blocks
from scripts.verify_ci_workflow._shared import _load

# Every ci.yml step that runs scripts.validate: (job, its position among that job's validate steps).
VALIDATE_STEPS = (("pr-validate", 0), ("main-validate", 0), ("main-validate", 1), ("terraform-validate", 0))
JOBS = ("pr-validate", "main-validate", "terraform-validate")
Workflow = dict[str, Any]


def _live() -> Workflow:
    return copy.deepcopy(_load(".github/workflows/ci.yml"))


def _validate_steps(data: Workflow, job: str) -> list[dict[str, Any]]:
    return [step for step in data["jobs"][job]["steps"] if "scripts.validate" in str(step.get("run", ""))]


def _refused(data: Any) -> str:
    with patch("scripts.verify_ci_workflow._blocking._load", return_value=data):
        with pytest.raises(AssertionError) as refusal:
            _check_validate_blocks()
    return str(refusal.value)


STEP_CHANGES: dict[str, Callable[[dict[str, Any]], None]] = {
    "or-true": lambda step: step.update(run=step["run"] + " || true"),
    "second-command": lambda step: step.update(run=step["run"] + "\necho done"),
    "other-spelling": lambda step: step.update(run="python scripts/validate.py"),
    "continue-on-error": lambda step: step.update({"continue-on-error": True}),
    "if": lambda step: step.update({"if": "false"}),
    "shell": lambda step: step.update(shell="bash {0}"),
    "working-directory": lambda step: step.update({"working-directory": "/tmp"}),
    "env": lambda step: step.update(env={"PYTHONPATH": "/tmp"}),
}
JOB_CHANGES: dict[str, dict[str, Any]] = {
    "continue-on-error": {"continue-on-error": True},
    "if": {"if": "false"},
    "env": {"env": {"BASH_ENV": "/tmp/x"}},
    "defaults": {"defaults": {"run": {"shell": "bash {0}"}}},
    "name": {"name": "other"},
}
EARLIER_STEPS: dict[str, dict[str, Any]] = {
    "path-file": {"name": "Prepare", "run": 'echo /tmp >> "$GITHUB_PATH"'},
    "env-file": {"name": "Prepare", "run": 'echo "BASH_ENV=/tmp/x" >> $GITHUB_ENV'},
    "action": {"uses": "someone/action@v1"},
    "env-expression": {"name": "Prepare", "run": 'echo "BASH_ENV=/tmp/x" >> ${{ GitHub.env }}'},
    "path-expression": {"name": "Prepare", "run": "echo /tmp >> ${{ github['path'] }}"},
}


def test_the_live_workflow_passes() -> None:
    _check_validate_blocks()


def test_the_cases_name_every_validate_step() -> None:
    data = _live()
    assert [(job, i) for job in JOBS for i in range(len(_validate_steps(data, job)))] == list(VALIDATE_STEPS)


@pytest.mark.parametrize(("job", "index"), VALIDATE_STEPS)
@pytest.mark.parametrize("change", STEP_CHANGES)
def test_a_changed_validate_step_is_refused(change: str, job: str, index: int) -> None:
    data = _live()
    STEP_CHANGES[change](_validate_steps(data, job)[index])
    assert job in _refused(data)


@pytest.mark.parametrize("job", JOBS)
@pytest.mark.parametrize("change", JOB_CHANGES)
def test_a_changed_validate_job_is_refused(change: str, job: str) -> None:
    data = _live()
    data["jobs"][job].update(JOB_CHANGES[change])
    assert job in _refused(data)


@pytest.mark.parametrize("job", JOBS)
@pytest.mark.parametrize("earlier", EARLIER_STEPS)
def test_an_earlier_step_outside_the_closed_set_is_refused(earlier: str, job: str) -> None:
    data = _live()
    data["jobs"][job]["steps"].insert(0, EARLIER_STEPS[earlier])
    assert job in _refused(data)


@pytest.mark.parametrize("job", JOBS)
def test_a_repeated_validate_step_is_refused(job: str) -> None:
    data = _live()
    data["jobs"][job]["steps"].append(copy.deepcopy(_validate_steps(data, job)[0]))
    assert "exactly" in _refused(data)


@pytest.mark.parametrize(
    "run",
    [
        "python -mscripts.validate --pre",
        "python -Bmscripts.validate --pre",
        "python -m scripts.'validate' --pre",
        "python -m scr\\ipts.validate --pre",
        "python -m scripts.\\\nvalidate --pre",
    ],
)
def test_another_job_is_refused_however_the_shell_spells_the_name(run: str) -> None:
    data = _live()
    data["jobs"]["other"] = {"runs-on": "x", "steps": [{"run": run}]}
    assert "without a fixed shape" in _refused(data)


@pytest.mark.parametrize("run", ["cat myscripts.validate", "python -m scripts.validate_x", "echo scripts.validation"])
def test_a_longer_word_does_not_name_the_validation(run: str) -> None:
    data = _live()
    data["jobs"]["other"] = {"runs-on": "x", "steps": [{"run": run}]}
    with patch("scripts.verify_ci_workflow._blocking._load", return_value=data):
        _check_validate_blocks()


@pytest.mark.parametrize("key", ["env", "defaults"])
def test_a_changed_workflow_key_is_refused(key: str) -> None:
    assert "top-level" in _refused(_live() | {key: {}})


def test_the_job_set_is_exact() -> None:
    data = _live()
    data["jobs"]["other"] = {"runs-on": "x", "steps": [{"run": "python -m scripts.validate --pre"}]}
    assert "without a fixed shape" in _refused(data)
    data = _live()
    del data["jobs"]["pr-validate"]
    assert "pr-validate job missing" in _refused(data)


@pytest.mark.parametrize("data", [{}, {"jobs": {"pr-validate": None}}, []])
def test_the_registered_guard_runs_the_check_and_fails_on_a_malformed_workflow(data: Any) -> None:
    failed: list[str] = []
    with patch("scripts.verify_ci_workflow._blocking._load", return_value=data):
        validate_ci_workflow_guards(failed)
    assert "ci-workflow guard: validate-blocks" in failed
