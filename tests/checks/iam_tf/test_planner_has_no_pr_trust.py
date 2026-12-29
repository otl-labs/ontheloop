"""The planner role serves the scheduled drift detection on main alone (rec-6600, Decision 238 cl.6).

One trust statement (main subject, the drift workflow, reserved session name) and exactly the drift job's own policy
statements over the shared refresh-read surface. The session conditions of the two reserved statements are held by
validate_convergence_writer_isolation and validate_planner_secret_value_reads.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.checks.iam_tf._ci_platform_role_iam import (
    _attr_raw,
    _hcl_statement_blocks,
    _jsonencode_statement_blocks,
    _parse_hcl_statement,
)
from tests.checks.iam_tf._platform_security_hcl import _block_body, _mask, _strip_comments

_PIPELINE = Path(__file__).resolve().parents[3] / "terraform" / "personal" / "oidc_pipeline_roles.tf"
_CLAIM = "token.actions.githubusercontent.com"
_SUBJECT = "repo:${repo}:ref:refs/heads/main"
_WORKFLOW_REF = "otl-labs/ontheloop/.github/workflows/terraform-drift.yml@refs/heads/main"
_EXPECTED_CONDITION = {
    "StringEquals": {
        f"{_CLAIM}:aud": '"sts.amazonaws.com"',
        "sts:RoleSessionName": "local.convergence_writer_session_name",
        f"{_CLAIM}:job_workflow_ref": f'"{_WORKFLOW_REF}"',
    },
    "StringLike": {f"{_CLAIM}:sub": f'flatten([forrepoinlocal.github_repos:["{_SUBJECT}"]])'},
}
_EXPECTED_SIDS = [
    "ConvergenceRecordWrite",
    "DriftSessionSecretParameterRead",
    "DuckLakeWriterInvoke",
    "DuckLakeWriterInvokeViaUrlOnly",
    "TfstateNativeLockFile",
]


def _block(text: str, kind: str, rtype: str) -> str:
    match = re.search(rf'^{kind}\s+"{rtype}"\s+"github_ci_planner"\s*\{{', text, re.M)
    assert match, f"{kind} {rtype}.github_ci_planner not found"
    return _block_body(text, match.end() - 1)


def _condition(statement: str) -> dict[str, dict[str, str]]:
    """operator -> {key: whitespace-free value} of the statement's Condition; {} when it has none."""
    found = re.search(r"\bCondition\s*=\s*\{", _mask(statement))
    if found is None:
        return {}
    body = _block_body(statement, found.end() - 1)
    out: dict[str, dict[str, str]] = {}
    for op in re.finditer(r"^\s*(\w+)\s*=\s*\{", _mask(body), re.M):
        inner = _block_body(body, op.end() - 1)
        keys = list(re.finditer(r'^\s*"([^"]+)"\s*=', inner, re.M))
        ends = [k.start() for k in keys[1:]] + [len(inner)]
        out[op.group(1)] = {k.group(1): re.sub(r"\s+", "", inner[k.end() : end]) for k, end in zip(keys, ends, strict=True)}
    return out


def trust_problems(text: str) -> list[str]:
    """Why the planner's trust is not one statement admitting only the reserved session on main."""
    role = _block(_strip_comments(text), "resource", "aws_iam_role")
    statements = _jsonencode_statement_blocks(role)
    if len(statements) != 1:
        return [f"{len(statements)} trust statements, expected 1"]
    out = []
    if not re.search(r'\bAction\s*=\s*"sts:AssumeRoleWithWebIdentity"', statements[0]):
        out.append("action is not sts:AssumeRoleWithWebIdentity alone")
    if not re.search(r"\bFederated\s*=\s*aws_iam_openid_connect_provider\.github_actions\.arn\s*\}", statements[0]):
        out.append("principal is not the GitHub OIDC provider alone")
    condition = _condition(statements[0])
    if condition != _EXPECTED_CONDITION:
        out.append(f"condition is {condition}")
    return out


def policy_problems(text: str) -> list[str]:
    """Why the planner's own policy statements are not exactly the drift job's."""
    doc = _block(_strip_comments(text), "data", "aws_iam_policy_document")
    out = []
    if _attr_raw(doc, "source_policy_documents") != "[data.aws_iam_policy_document.ci_full_refresh_read.json]":
        out.append("sources another policy document")
    sids = sorted(str(_parse_hcl_statement(block).sid) for block in _hcl_statement_blocks(doc))
    if sids != _EXPECTED_SIDS:
        out.append(f"statements are {sids}")
    return out


def _real() -> str:
    return _PIPELINE.read_text(encoding="utf-8")


def test_planner_trusts_only_the_main_drift_session() -> None:
    assert trust_problems(_real()) == []


def test_planner_policy_is_the_drift_set_alone() -> None:
    assert policy_problems(_real()) == []


_SECOND = """      },
      {
        Effect    = "Allow"
        Principal = { Federated = aws_iam_openid_connect_provider.github_actions.arn }
        Action    = "sts:AssumeRoleWithWebIdentity"
      }
    ]
  })
}
"""
_TRUST_MUTATIONS = {
    "second_statement": ("      }\n    ]\n  })\n}\n", _SECOND),
    "pull_request_subject": (f'"{_SUBJECT}"\n', f'"{_SUBJECT}",\n                "repo:${{repo}}:pull_request"\n'),
    "wildcard_subject": (f'"{_SUBJECT}"\n', '"repo:${repo}:*"\n'),
    "session_name_dropped": (
        '            "sts:RoleSessionName"                                  = local.convergence_writer_session_name\n',
        "",
    ),
    "workflow_dropped": (f'            "{_CLAIM}:job_workflow_ref" = "{_WORKFLOW_REF}"\n', ""),
    "workflow_at_any_ref": ("terraform-drift.yml@refs/heads/main", "terraform-drift.yml@*"),
    "operator_loosened": ("          StringEquals = {\n", "          StringLikeIfExists = {\n"),
    "principal_widened": ("Federated = aws_iam_openid_connect_provider.github_actions.arn\n", 'AWS = "*"\n'),
}


@pytest.mark.parametrize("name", sorted(_TRUST_MUTATIONS))
def test_a_changed_trust_is_red(name: str) -> None:
    old, new = _TRUST_MUTATIONS[name]
    mutated = _real().replace(old, new, 1)
    assert mutated != _real()
    assert trust_problems(mutated) != []


def test_an_added_or_dropped_grant_is_red() -> None:
    anchor = 'data "aws_iam_policy_document" "github_ci_planner" {\n'
    extra = '  statement {\n    sid       = "Extra"\n    actions   = ["s3:GetObject"]\n    resources = ["*"]\n  }\n'
    assert policy_problems(_real().replace(anchor, anchor + extra, 1)) != []
    assert policy_problems(_real().replace('"TfstateNativeLockFile"', '"Other"', 1)) != []
