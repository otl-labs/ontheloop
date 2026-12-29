"""The code-deploy role is assumed from the three deploy workflows on main alone (rec-7543)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.checks.iam_tf._ci_platform_role_iam import _jsonencode_statement_blocks
from tests.checks.iam_tf._platform_security_hcl import _block_body, _strip_comments

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[3]
_PIPELINE = _ROOT / "terraform" / "personal" / "oidc_pipeline_roles.tf"
_WORKFLOWS = _ROOT / ".github" / "workflows"
_CLAIM = "token.actions.githubusercontent.com"
_SUBJECT = "repo:${repo}:ref:refs/heads/main"
_DEPLOY_WORKFLOWS = ["deploy-ducklake-lambdas.yml", "deploy-prod-lambdas.yml", "deploy-telemetry-content.yml"]
_ROLE_USE = re.compile(r"^[^#\n]*role-to-assume:[^#\n]*:role/agent-platform-github-ci-deploy(?![\w-])", re.M)


def _ref(workflow: str, at: str = "refs/heads/main") -> str:
    return f'"otl-labs/ontheloop/.github/workflows/{workflow}@{at}"'


def trust_problems(text: str) -> list[str]:
    """Why the deploy role's trust is not one statement for main and exactly the three deploy workflows."""
    code = _strip_comments(text)
    head = re.search(r'^resource\s+"aws_iam_role"\s+"github_ci_deploy"\s*\{', code, re.M)
    assert head, "aws_iam_role.github_ci_deploy not found"
    statements = _jsonencode_statement_blocks(_block_body(code, head.end() - 1))
    if len(statements) != 1:
        return [f"{len(statements)} trust statements, expected 1"]
    statement = re.sub(r"\s+", "", statements[0])
    head_part, condition = statement.split("Condition=", 1)
    condition = "Condition=" + condition
    refs = ",".join(_ref(w) for w in _DEPLOY_WORKFLOWS)
    expected = (
        f'Condition={{StringEquals={{"{_CLAIM}:aud"="sts.amazonaws.com""{_CLAIM}:job_workflow_ref"=[{refs},]}}'
        f'StringLike={{"{_CLAIM}:sub"=flatten([forrepoinlocal.github_repos:["{_SUBJECT}"]])}}}}'
    )
    allow = (
        '{Effect="Allow"Principal={Federated=aws_iam_openid_connect_provider.github_actions.arn}'
        'Action="sts:AssumeRoleWithWebIdentity"'
    )
    if head_part != allow:
        return [f"statement opens {head_part}"]
    return [] if condition == expected + "}" else [f"condition is {condition}"]


def test_deploy_role_trusts_the_three_deploy_workflows() -> None:
    assert trust_problems(_PIPELINE.read_text(encoding="utf-8")) == []


def test_every_workflow_that_assumes_the_role_is_trusted() -> None:
    users = sorted(p.name for p in _WORKFLOWS.glob("*.yml") if _ROLE_USE.search(p.read_text(encoding="utf-8")))
    assert users == _DEPLOY_WORKFLOWS


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Principal = {", 'Principal = { AWS = "*", '),
        ('"sts:AssumeRoleWithWebIdentity"', '["sts:AssumeRoleWithWebIdentity", "sts:AssumeRole"]'),
    ],
    ids=["principal_widened", "action_widened"],
)
def test_a_widened_statement_is_red(old: str, new: str) -> None:
    text = _PIPELINE.read_text(encoding="utf-8")
    start = text.index('resource "aws_iam_role" "github_ci_deploy"')
    assert trust_problems(text[:start] + text[start:].replace(old, new, 1)) != []


@pytest.mark.parametrize(
    "line",
    [
        'role-to-assume: "arn:aws:iam::1:role/agent-platform-github-ci-deploy"',
        "role-to-assume: arn:aws:iam::1:role/agent-platform-github-ci-deploy # deploy",
    ],
    ids=["quoted", "commented"],
)
def test_a_quoted_or_commented_role_use_is_seen(line: str) -> None:
    assert _ROLE_USE.search(f"          {line}\n")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (f"              {_ref('deploy-prod-lambdas.yml')},\n", ""),
        (_ref("deploy-prod-lambdas.yml"), _ref("ci.yml")),
        (_ref("deploy-prod-lambdas.yml"), _ref("deploy-prod-lambdas.yml", "*")),
        (
            f"              {_ref('deploy-prod-lambdas.yml')},\n",
            f"              {_ref('deploy-prod-lambdas.yml')},\n              {_ref('ci.yml')},\n",
        ),
    ],
    ids=["dropped", "replaced", "any_ref", "added"],
)
def test_a_changed_workflow_list_is_red(old: str, new: str) -> None:
    text = _PIPELINE.read_text(encoding="utf-8")
    assert text.count(old) == 1
    assert trust_problems(text.replace(old, new)) != []
