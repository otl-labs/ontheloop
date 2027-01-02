"""The post-job pins validate_persona_verdict_chain calls (PLAN-persona-verdict-app-post; Decision 271 cl.4, Decision 273).

post is the one job that holds the verdict App token: in the persona-verdict-app Environment, behind the block-mode filter,
its work-out step builds the personas' check bodies, its gate step adds the gate's and its post step then mints, posts and
revokes. It carries exactly its pinned condition, needs, permissions and step sequence; packages reach it only as the
hash-locked wheelhouse; the floor, switch and final-check rules stay in _persona_verdict_floor (applied to every covered
job), so this helper pins only their places in post's sequence.
Across .github/workflows/ no other job names the App Environment and no other file holds the App role name; that fence is
advisory in --pre (the chain check's pre_globs match only persona-verdict*.yml) and binding in the full tier.
Imports nothing from scripts/personas/.
"""

from __future__ import annotations

import json
from typing import Any

from scripts.checks.ci_guards._persona_verdict_keyed import (
    ACCOUNT_ENV,
    FLOOR,
    NOT_EMPTY_RUN,
    PIP_INSTALL,
    REGION_ENV,
    RUN_PREFIX,
    SELF_CHECK,
    VERDICT,
    WHEELS,
    _map,
    _run,
    _steps,
    _unwrap,
    _verb,
)
from scripts.checks.misc.validate_persona_verdict_egress import DOCKER_TOKEN, _logical_lines

ENVIRONMENT = "persona-verdict-app"
APP_ROLE = "agent-platform-github-ci-persona-verdict-app"
W = f"{VERDICT}: post job"
CONDITION = f"!cancelled() && {NOT_EMPTY_RUN}"
NEEDS = ["prepare", "run", "run-fallback", "keyprep"]
PERMISSIONS = {"checks": "read", "contents": "read", "pull-requests": "read", "actions": "read", "id-token": "write"}
VERBS = ["egress-floor", "egress-self-check", "work-out", "gate", "post", "egress-self-check"]
SEQUENCE = (
    "filter",
    "checkout",
    "floor",
    "mkdir",
    "self-check",
    "setup-python",
    "wheels",
    "install",
    "results",
    "results-fallback",
    "work-out",
    "gate",
    "post",
    "final-check",
)
# The attempt that last ran the uploading job; empty when it did not run, so the name matches no artifact (rec-6362).
RUN_RESULTS = "persona-verdict-results-${{ needs.run.outputs.results_attempt }}"
FALLBACK_RESULTS = "persona-verdict-results-fallback-${{ needs.run-fallback.outputs.results_attempt }}"
ARTIFACTS = {RUN_RESULTS, FALLBACK_RESULTS, WHEELS}
OPTIONAL = {RUN_RESULTS, FALLBACK_RESULTS}
DOWNLOAD_INPUTS = {"name", "path"}
STEP_ENV = {
    "work-out": {"GH_TOKEN": "${{ github.token }}", "PERSONA_FALLBACK_RESULT": "${{ needs.run-fallback.result }}"},
    "gate": {"GH_TOKEN": "${{ github.token }}"},
    "post": {"AWS_ACCOUNT_ID": ACCOUNT_ENV, "PERSONA_AWS_REGION": REGION_ENV},
}
MKDIR = 'mkdir -p "$RUNNER_TEMP/work"'


def _kind(step: dict[str, Any]) -> str:
    uses, run = str(step.get("uses", "")), _run(step)
    if uses.startswith("step-security/harden-runner@"):
        return "filter"
    if uses.startswith("actions/checkout@"):
        return "checkout"
    if uses.startswith("actions/setup-python@"):
        return "setup-python"
    if uses.startswith("actions/download-artifact@"):
        name = _map(step.get("with")).get("name")
        kinds = {
            WHEELS: "wheels",
            RUN_RESULTS: "results",
            FALLBACK_RESULTS: "results-fallback",
        }
        return kinds.get(str(name), "download?")
    if run == FLOOR:
        return "floor"
    if run == MKDIR:
        return "mkdir"
    if run == SELF_CHECK:
        return "final-check" if str(step.get("if", "")).strip() == "always()" else "self-check"
    if run == PIP_INSTALL:
        return "install"
    if run in (RUN_PREFIX + "work-out", RUN_PREFIX + "gate", RUN_PREFIX + "post"):
        return run.removeprefix(RUN_PREFIX)
    return "other"


def _job_problems(job: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if _unwrap(job.get("if", "")) != CONDITION:
        out.append(f"{W} condition is not {CONDITION}")
    if job.get("needs") != NEEDS:
        out.append(f"{W} needs are not exactly {NEEDS}")
    if job.get("environment") != ENVIRONMENT:
        out.append(f"{W} does not name exactly the {ENVIRONMENT} Environment")
    if job.get("permissions") != PERMISSIONS:
        out.append(f"{W} permissions are not exactly {PERMISSIONS}")
    for key in ("continue-on-error", "container", "services", "uses", "env", "defaults"):
        if key in job:
            out.append(f"{W} sets {key}")
    return out


def _artifact_problems(step: dict[str, Any]) -> list[str]:
    out: list[str] = []
    action, artifact = str(step.get("uses", "")).split("@", 1)[0], _map(step.get("with")).get("name")
    if action == "actions/upload-artifact":
        out.append(f"{W} uploads {artifact!r}")
    if action == "actions/download-artifact":
        if artifact not in ARTIFACTS:
            out.append(f"{W} downloads {artifact!r}")
        if set(_map(step.get("with"))) != DOWNLOAD_INPUTS:
            out.append(f"{W} download of {artifact} does not take exactly name and path")
    coe = "continue-on-error" in step
    if coe and not (action == "actions/download-artifact" and artifact in OPTIONAL and step["continue-on-error"] is True):
        out.append(f"{W} has a step with continue-on-error other than the results and fallback results downloads")
    if not coe and artifact in OPTIONAL:
        out.append(f"{W} download of {artifact} lacks continue-on-error: true")
    return out


def _step_problems(job: dict[str, Any]) -> list[str]:
    out: list[str] = []
    steps = _steps(job)
    kinds = [_kind(s) for s in steps]
    if tuple(kinds) != SEQUENCE:
        out.append(f"{W} steps are not exactly {list(SEQUENCE)} (found {kinds})")
    for step in steps:
        uses = str(step.get("uses", ""))
        if "configure-aws-credentials" in uses:
            out.append(f"{W} has a configure-aws-credentials step")
        if uses.startswith("./"):
            out.append(f"{W} uses the local action {uses}")
        if "run" in step and not step.get("id"):
            out.append(f"{W} has a run: step without an id")
        if any(DOCKER_TOKEN.search(line) for line in _logical_lines(str(step.get("run", "")))):
            out.append(f"{W} runs a docker command")
        out.extend(_artifact_problems(step))
    pips = [_run(s) for s in steps if "pip " in str(s.get("run", ""))]
    if pips != [PIP_INSTALL]:
        out.append(f"{W} pip lines are not exactly the keyed offline install")
    verbs = [_verb(s) for s in steps if _verb(s) is not None]
    if verbs != VERBS:
        out.append(f"{W} run.py verbs are not exactly {VERBS}")
    for kind, want in STEP_ENV.items():
        env = _map(steps[kinds.index(kind)].get("env")) if kind in kinds else {"PERSONA_SNAPSHOT": "", **want}
        if set(env) != set(want) | {"PERSONA_SNAPSHOT"} or any(env.get(k) != v for k, v in want.items()):
            out.append(f"{W} {kind} step env is not exactly {sorted(want)} and PERSONA_SNAPSHOT as pinned")
    return out


def _fence_problems(workflows: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for rel, doc in sorted(workflows.items()):
        for name, job in _map(_map(doc).get("jobs")).items():
            env = _map(job).get("environment")
            env_name = env.get("name") if isinstance(env, dict) else env
            if env_name == ENVIRONMENT and not (rel == "persona-verdict.yml" and name == "post"):
                out.append(f".github/workflows/{rel}: job {name} names the {ENVIRONMENT} Environment")
        if rel != "persona-verdict.yml" and APP_ROLE in json.dumps(doc, default=str):
            out.append(f".github/workflows/{rel}: holds the verdict App role name")
    return out


def post_problems(doc: dict[str, Any], workflows: dict[str, Any] | None = None) -> list[str]:
    post = _map(_map(doc.get("jobs")).get("post"))
    if not post:
        return []
    return _job_problems(post) + _step_problems(post) + _fence_problems(workflows or {})
