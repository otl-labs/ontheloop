"""VP helper: the ci.yml jobs that run scripts.validate keep one fixed shape, so their result is the validation's."""

from __future__ import annotations

import re
from typing import Any

from scripts.verify_ci_workflow._shared import FAST_STEP_IF, FULL_STEP_IF, _load

# Closed sets: a pull request that needs another name adds it here in the same change. An addition loosens the check, so it
# needs a human-confirmed plan that names it (Decision 235 cl.1).
_WORKFLOW_KEYS = {"name", "on", "permissions", "jobs"}
_JOB_KEYS = {"if", "runs-on", "timeout-minutes", "concurrency", "permissions", "outputs", "steps"}
_STEP_KEYS = {"name", "if", "env", "run"}
# One string: validate_range_legs reads a constant equal to the push-base variable's name as a module that judges a diff.
_STEP_ENV = set("APPROVED_TEXT_GH_TOKEN FULL_TIER_PREV GITHUB_EVENT_BEFORE PROOF_EVIDENCE_GH_TOKEN PYTHONUNBUFFERED".split())
# Actions that may run before a validate step, without their ref.
_EARLIER_ACTIONS = {
    "./.github/actions/aws-region",
    "actions/cache",
    "actions/checkout",
    "actions/setup-python",
    "actions/upload-artifact",
    "aws-actions/configure-aws-credentials",
    "hashicorp/setup-terraform",
}
# A whole word, or one attached to python's -m.
_VALIDATE_RE = re.compile(r"(?<!\w)(?:-[A-Za-z]*m)?scripts[./]validate\b")
# The shell drops quotes, backslashes and line continuations from a word, so names are matched without them.
_SHELL_DROPPED_RE = re.compile(r"\\\n|[\"'\\]")
# GitHub also serves the two files as expressions, which ignore case.
_JOB_ENVIRONMENT_FILE_RE = re.compile(r"GITHUB_(?:ENV|PATH)\b|(?i:\bgithub\s*(?:\.|\[)\s*(?:env|path)\b)")

# job -> (its if, {validate command: that step's if})
_BLOCKING_JOBS: dict[str, tuple[str | None, dict[str, str | None]]] = {
    "pr-validate": ("github.event_name == 'pull_request'", {"python -m scripts.validate --pre": None}),
    "main-validate": (
        "github.event_name == 'push'",
        {"python -m scripts.validate": FULL_STEP_IF, "python -m scripts.validate --pre": FAST_STEP_IF},
    ),
    "terraform-validate": (None, {"python -m scripts.validate --terraform-only": None}),
}


def _check_validate_blocks() -> None:
    """Each step that runs scripts.validate, and the job around it, holds only what these closed sets list."""
    data = _load(".github/workflows/ci.yml")
    _assert_closed(data, _WORKFLOW_KEYS, "ci.yml has top-level key(s)")
    runs = {name for name, job in data["jobs"].items() if any(map(_runs_validate, job.get("steps", [])))}
    extra = sorted(runs - set(_BLOCKING_JOBS))
    assert not extra, f"ci.yml job(s) run scripts.validate without a fixed shape in _BLOCKING_JOBS: {extra}"
    for name, (job_if, commands) in _BLOCKING_JOBS.items():
        job = data["jobs"].get(name)
        assert job is not None, f"{name} job missing from ci.yml"
        _assert_closed(job, _JOB_KEYS, f"{name} has job key(s)")
        assert job.get("if") == job_if, f"{name}.if must be {job_if!r}, got {job.get('if')!r}"
        steps = job.get("steps", [])
        found = [index for index, step in enumerate(steps) if _runs_validate(step)]
        got = sorted(str(steps[index]["run"]).strip() for index in found)
        assert got == sorted(commands), f"{name} must run scripts.validate exactly as {sorted(commands)}, got {got}"
        for index in found:
            command = str(steps[index]["run"]).strip()
            _assert_step_shape(steps[index], f"{name}: {command!r}", commands[command])
        for step in steps[: found[-1]]:
            _assert_earlier_step(step, name)


def _runs_validate(step: dict[str, Any]) -> bool:
    return bool(_VALIDATE_RE.search(_shell_words(step)))


def _shell_words(step: dict[str, Any]) -> str:
    return _SHELL_DROPPED_RE.sub("", str(step.get("run", "")))


def _assert_closed(names: dict[str, Any], allowed: set[str], label: str) -> None:
    extra = sorted(set(names) - allowed)
    assert not extra, f"{label} outside the closed set: {extra}"


def _assert_step_shape(step: dict[str, Any], label: str, step_if: str | None) -> None:
    _assert_closed(step, _STEP_KEYS, f"{label} has step key(s)")
    assert step.get("if") == step_if, f"{label} if must be {step_if!r}, got {step.get('if')!r}"
    _assert_closed(step.get("env") or {}, _STEP_ENV, f"{label} sets environment variable(s)")


def _assert_earlier_step(step: dict[str, Any], job: str) -> None:
    action = str(step.get("uses", "")).split("@")[0]
    assert not action or action in _EARLIER_ACTIONS, f"{job} runs {action} before scripts.validate, outside the closed set"
    assert not _JOB_ENVIRONMENT_FILE_RE.search(_shell_words(step)), (
        f"{job} step {step.get('name')!r} changes the environment of the validate step after it"
    )
