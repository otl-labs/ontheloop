"""Predicates (j) and (k) of the tf-trusted-plan fence, called directly (PLAN-trusted-plan-github-root PR 4)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.ci_guards import _trusted_plan_role_partition as part

ARN = "arn:aws:iam::${{ secrets.AWS_ACCOUNT_ID }}:role/"
KEY = "${{ secrets.TF_GITHUB_PLAN_APP_PRIVATE_KEY }}"


def _assume(role: str) -> dict[str, Any]:
    return {"uses": "aws-actions/configure-aws-credentials@" + "a" * 40, "with": {"role-to-assume": ARN + role}}


def _wf(
    *steps: dict[str, Any], env_name: str | None = None, extra: dict[str, Any] | None = None, **top: Any
) -> dict[str, Any]:
    job: dict[str, Any] = {"steps": list(steps), **(extra or {})}
    if env_name:
        job["environment"] = env_name
    return {"jobs": {"plan": job}, **top}


def _github_role_wf(role: str) -> dict[str, Any]:
    return _wf(_assume(role), env_name=part.ENV)


J = part.check_role_partition
K = part.check_key_location


@pytest.mark.parametrize(
    "check, workflows, expect",
    [
        (J, {part.GITHUB_WORKFLOW: _github_role_wf(part.SHARED_ROLE)}, "j: terraform-github-plan.yml:plan"),
        (J, {part.GITHUB_WORKFLOW: _github_role_wf("agent-platform-github-ci-planner")}, "j: terraform-github-plan.yml:plan"),
        (J, {part.PERSONAL_WORKFLOW: _github_role_wf(part.GITHUB_ROLE)}, "j: terraform-plan-trusted.yml:plan"),
        (J, {"other.yml": _github_role_wf(part.GITHUB_ROLE)}, "j: other.yml:plan"),
        (J, {"other.yml": _github_role_wf(part.SHARED_ROLE)}, "j: other.yml:plan"),
        (K, {part.GITHUB_WORKFLOW: _wf({"run": "x", "env": {"K": KEY}})}, "k: "),
        (K, {"other.yml": _wf({"run": "x", "env": {"K": KEY}})}, "k: "),
        (K, {"other.yml": _wf({"run": "x"}, extra={"env": {"K": KEY}})}, "k: "),
        (K, {"other.yml": _wf({"run": "x"}, env={"K": KEY})}, "k: "),
        (K, {"other.yml": {"jobs": {"call": {"uses": "./.github/workflows/x.yml", "secrets": {"K": KEY}}}}}, "k: "),
        (
            K,
            {
                "other.yml": _wf(
                    {"run": "x"}, extra={"container": {"image": "i", "credentials": {"username": "u", "password": KEY}}}
                )
            },
            "k: ",
        ),
        (K, {"other.yml": _wf({"run": "x", "env": {"K": "${{ secrets['TF_GITHUB_PLAN_APP_PRIVATE_KEY'] }}"}})}, "k: "),
        (K, {"other.yml": _wf({"run": "x", "env": {"K": KEY}}, env_name="other-env")}, "k: "),
    ],
)
def test_role_partition_and_key_location_red_cases(check, workflows: dict, expect: str) -> None:
    assert any(line.startswith(expect) for line in check(workflows))


def test_green_cases_and_empty_failure_paths() -> None:
    header_only = {part.PERSONAL_WORKFLOW: _github_role_wf(part.SHARED_ROLE)}
    assert part.check_role_partition(header_only) == []
    assert part.check_role_partition({part.GITHUB_WORKFLOW: _github_role_wf(part.GITHUB_ROLE)}) == []
    assert part.check_role_partition({"x.yml": {"jobs": "bad"}, "y.yml": {"jobs": {"a": "bad"}}}) == []
    assert (
        part.check_role_partition(
            {"x.yml": _wf({"uses": "other/action@v1"}, {"uses": "aws-actions/configure-aws-credentials@v6"})}
        )
        == []
    )
    assert part.check_key_location({"x.yml": _wf({"run": "echo hi"}), "y.yml": _github_role_wf(part.GITHUB_ROLE)}) == []
    ok = _wf({"run": "x", "env": {"K": KEY}}, env_name=part.ENV)
    assert part.check_key_location({part.GITHUB_WORKFLOW: ok}) == []
    dict_env = {"jobs": {"p": {"environment": {"name": part.ENV}, "steps": [{"run": "x", "env": {"K": KEY}}]}}}
    assert part.check_key_location({"x.yml": dict_env}) == []
    assert part.check_key_location({"x.yml": {"jobs": {"p": {"steps": [{"run": "x"}]}}}}) == []


# --- the apply workflow's preview job: the one other place the personal plan role may sign in

ROOT = Path(__file__).resolve().parents[3]
PLAN_ROLE = ARN + part.SHARED_ROLE
SIGN_IN = "aws-actions/configure-aws-credentials@" + "a" * 40
Break = Callable[[dict[str, Any]], Any]


def _real() -> dict[str, Any]:
    return yaml.safe_load((ROOT / ".github/workflows" / part.APPLY_WORKFLOW).read_text(encoding="utf-8"))


def _preview(workflow: dict[str, Any]) -> dict[str, Any]:
    return workflow["jobs"][part.PREVIEW_JOB]


def _sign_in(workflow: dict[str, Any]) -> dict[str, Any]:
    return next(step for step in _preview(workflow)["steps"] if step.get("id") == "assume")


def test_the_real_apply_workflow_passes() -> None:
    assert part.check_role_partition({part.APPLY_WORKFLOW: _real()}) == []
    assert part.SHARED_ROLE_WORKFLOWS == (part.PERSONAL_WORKFLOW, part.APPLY_WORKFLOW)


ROLE_SPELLINGS: list[tuple[str, Break]] = [
    (
        "the plan role in another job",
        lambda w: w["jobs"]["advisory-status"]["steps"].append({"uses": SIGN_IN, "with": {"role-to-assume": PLAN_ROLE}}),
    ),
    (
        "the plan role in the applying job",
        lambda w: w["jobs"]["gated-apply"]["steps"].insert(0, {"uses": SIGN_IN, "with": {"role-to-assume": PLAN_ROLE}}),
    ),
    (
        "the plan role named in another job's script",
        lambda w: w["jobs"]["gated-apply"]["steps"].append({"run": f"aws sts assume-role --role-arn x/{part.SHARED_ROLE}"}),
    ),
    ("the plan role in the workflow's env", lambda w: w.setdefault("env", {}).update({"ROLE": part.SHARED_ROLE})),
    (
        "a second sign-in in the preview",
        lambda w: _preview(w)["steps"].append({"uses": SIGN_IN, "with": {"role-to-assume": PLAN_ROLE}}),
    ),
    (
        "another role in the preview",
        lambda w: _preview(w)["steps"].append(
            {"uses": SIGN_IN, "with": {"role-to-assume": ARN + "agent-platform-github-ci-apply"}}
        ),
    ),
    (
        "the preview with another role only",
        lambda w: _sign_in(w)["with"].update({"role-to-assume": ARN + "agent-platform-github-ci-pr"}),
    ),
    (
        "a role chosen by an expression",
        lambda w: _sign_in(w)["with"].update(
            {
                "role-to-assume": "${{ github.event_name == 'push' && '"
                + part.SHARED_ROLE
                + "' || 'agent-platform-github-ci-apply' }}"
            }
        ),
    ),
    (
        "a role name built from an expression",
        lambda w: _sign_in(w)["with"].update({"role-to-assume": PLAN_ROLE + "${{ vars.SUFFIX }}"}),
    ),
    (
        "an account chosen twice",
        lambda w: _sign_in(w)["with"].update(
            {"role-to-assume": "arn:aws:iam::${{ vars.A }}${{ vars.B }}:role/" + part.SHARED_ROLE}
        ),
    ),
    ("the plan role in a script of the preview", lambda w: _preview(w)["steps"].append({"run": f"echo {part.SHARED_ROLE}"})),
    ("the preview outside the Environment", lambda w: _preview(w).pop("environment")),
    ("the preview in the approval Environment", lambda w: _preview(w).update({"environment": "tf-gated-apply"})),
    (
        "the github plan role",
        lambda w: w["jobs"]["advisory-status"]["steps"].append(
            {"uses": SIGN_IN, "with": {"role-to-assume": ARN + part.GITHUB_ROLE}}
        ),
    ),
]


@pytest.mark.parametrize(("what", "mutate"), ROLE_SPELLINGS, ids=[what for what, _ in ROLE_SPELLINGS])
def test_each_spelling_of_the_role_rule_is_refused(what: str, mutate: Break) -> None:
    workflow = copy.deepcopy(_real())
    mutate(workflow)
    found = part.check_role_partition({part.APPLY_WORKFLOW: workflow})
    assert found and all(line.startswith("j: ") for line in found), found


def test_no_other_workflow_gains_the_plan_role() -> None:
    other = {"jobs": {part.PREVIEW_JOB: copy.deepcopy(_preview(_real()))}}
    assert part.check_role_partition({"reconcile.yml": other}) == ["j: reconcile.yml:preview assumes a trusted plan role"]
