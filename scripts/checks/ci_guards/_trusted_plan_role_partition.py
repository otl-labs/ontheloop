"""Predicates (j) and (k) of the tf-trusted-plan fence (PLAN-trusted-plan-github-root PR 4, rec-4638).

Pure functions over parsed workflow mappings: no file reads. Each returns failure lines naming the file, job and rule only.

  (j) role partition: terraform-github-plan.yml assumes only the trusted github plan role; terraform-plan-trusted.yml
      never assumes it; no other workflow assumes either trusted role. A role is "named" by the role-to-assume value of a
      configure-aws-credentials step, never by raw file text. One exception (Decision 339): in terraform-apply-sandbox.yml
      the job named preview, and no other, assumes the trusted plan role and no other role. There the role's name may
      appear only as that one sign-in value, spelled out to its end, so an expression that could pick it is refused.
  (k) a job that reads TF_GITHUB_PLAN_APP_PRIVATE_KEY (any secrets reference in the job mapping, or in the workflow-level
      env that every job inherits) declares the tf-trusted-plan environment.
"""

from __future__ import annotations

import json
import re
from typing import Any

ENV = "tf-trusted-plan"
GITHUB_ROLE = "agent-platform-github-ci-trusted-github-plan"
SHARED_ROLE = "agent-platform-github-ci-trusted-plan"
GITHUB_WORKFLOW = "terraform-github-plan.yml"
PERSONAL_WORKFLOW = "terraform-plan-trusted.yml"
APPLY_WORKFLOW = "terraform-apply-sandbox.yml"
PREVIEW_JOB = "preview"
SHARED_ROLE_WORKFLOWS = (PERSONAL_WORKFLOW, APPLY_WORKFLOW)
_KEY_RE = re.compile(r"secrets\.TF_GITHUB_PLAN_APP_PRIVATE_KEY\b|secrets\[\s*['\"]TF_GITHUB_PLAN_APP_PRIVATE_KEY['\"]\s*\]")


def _jobs(wf: dict[str, Any]) -> dict[str, dict[str, Any]]:
    jobs = wf.get("jobs")
    return {k: v for k, v in jobs.items() if isinstance(v, dict)} if isinstance(jobs, dict) else {}


def _roles(job: dict[str, Any]) -> list[str]:
    steps = job.get("steps")
    found: list[str] = []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict) or not str(step.get("uses", "")).startswith("aws-actions/configure-aws-credentials"):
            continue
        with_ = step.get("with")
        value = with_.get("role-to-assume") if isinstance(with_, dict) else None
        if isinstance(value, str):
            found.append(value.rsplit("/", 1)[-1].strip())
    return found


def _env_name(job: dict[str, Any]) -> str | None:
    env = job.get("environment")
    if isinstance(env, dict):
        env = env.get("name")
    return str(env) if env is not None else None


def _apply_workflow(wf: dict[str, Any]) -> list[str]:
    """The preview job alone holds the trusted plan role, as its one plainly spelled sign-in, in the fenced Environment."""
    out: list[str] = []
    name = APPLY_WORKFLOW
    if SHARED_ROLE in json.dumps({k: v for k, v in wf.items() if k != "jobs"}, default=str):
        out.append(f"j: {name} names the trusted plan role outside a job")
    for jid, job in _jobs(wf).items():
        roles = _roles(job)
        mentions = json.dumps(job, default=str).count(SHARED_ROLE)
        plain = sum(1 for step in job.get("steps") or [] if _plain_shared_sign_in(step))
        if jid != PREVIEW_JOB:
            if mentions:
                out.append(f"j: {name}:{jid} names the trusted plan role outside the {PREVIEW_JOB} job")
            continue
        if _env_name(job) != ENV:
            out.append(f"j: {name}:{jid} holds the trusted plan role without environment {ENV}")
        if mentions != plain or plain != 1 or roles != [SHARED_ROLE]:
            out.append(f"j: {name}:{jid} must assume the trusted plan role once, spelled out, and no other role")
    return out


def _plain_shared_sign_in(step: object) -> bool:
    if not isinstance(step, dict) or not str(step.get("uses", "")).startswith("aws-actions/configure-aws-credentials"):
        return False
    with_ = step.get("with")
    value = with_.get("role-to-assume") if isinstance(with_, dict) else None
    return isinstance(value, str) and value.count("${{") == 1 and value.endswith(f":role/{SHARED_ROLE}")


def check_role_partition(workflows: dict[str, dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for name, wf in workflows.items():
        if name == APPLY_WORKFLOW:
            out += _apply_workflow(wf)
            out += [
                f"j: {name}:{jid} assumes the trusted github plan role"
                for jid, job in _jobs(wf).items()
                if GITHUB_ROLE in _roles(job)
            ]
            continue
        for jid, job in _jobs(wf).items():
            for role in _roles(job):
                if name == GITHUB_WORKFLOW and role != GITHUB_ROLE:
                    out.append(f"j: {name}:{jid} assumes a role other than the trusted github plan role")
                elif name == PERSONAL_WORKFLOW and role == GITHUB_ROLE:
                    out.append(f"j: {name}:{jid} assumes the trusted github plan role")
                elif name not in (GITHUB_WORKFLOW, PERSONAL_WORKFLOW) and role in (GITHUB_ROLE, SHARED_ROLE):
                    out.append(f"j: {name}:{jid} assumes a trusted plan role")
    return out


def check_key_location(workflows: dict[str, dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for name, wf in workflows.items():
        inherited = bool(_KEY_RE.search(json.dumps(wf.get("env", {}), default=str)))
        for jid, job in _jobs(wf).items():
            if (inherited or _KEY_RE.search(json.dumps(job, default=str))) and _env_name(job) != ENV:
                out.append(f"k: {name}:{jid} reads the plan App key without environment {ENV}")
    return out
