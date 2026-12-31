"""rec-5026: the management account's admin lane (user org-admin-operator, role OrganizationAdmin) is keyless and bounded.

Text tests over terraform/organization's management_admin.tf and its policy templates (PLAN-sit-organization,
Decision 256 cl.3, Decision 237). Every predicate returns a problem list, so each red case drives the real predicate.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from tests.checks.iam_tf._organization_admin_grant import (
    ROOT_TASK,
    grant_problems,
    group_problems,
    lane_problems,
    new_verb_problems,
    sid_set_problems,
    template_syntax_problems,
    trust_problems,
)
from tests.checks.iam_tf._organization_admin_grant import read_root as _read
from tests.checks.iam_tf._organization_sittings import (
    ENTRY_SCRIPTS,
    FIRST_SCRIPTS,
    MANAGEMENT,
    MEMBER_SCRIPTS,
    OTHER,
    SIT,
    World,
    run_sitting,
)

_PREDICATES = (
    lane_problems,
    group_problems,
    trust_problems,
    grant_problems,
    sid_set_problems,
    new_verb_problems,
    template_syntax_problems,
)


@pytest.mark.parametrize("predicate", _PREDICATES, ids=lambda p: p.__name__)
def test_real_tree(predicate: Callable[[dict[str, str]], list[str]]) -> None:
    assert predicate(_read()) == []


def _edit(file: str, old: str, new: str) -> Callable[[dict[str, str]], dict[str, str]]:
    return lambda f: {**f, file: f[file].replace(old, new, 1)}


_ADMIN = "organization_admin.json.tftpl"
_REDS: dict[str, tuple[Callable[[dict[str, str]], list[str]], Callable[[dict[str, str]], dict[str, str]]]] = {
    "access key resource": (
        lane_problems,
        lambda f: {
            **f,
            "management_admin.tf": f["management_admin.tf"] + 'resource "aws_iam_access_key" "x" {\n  user = "u"\n}\n',
        },
    ),
    "templatefile outside try": (
        lane_problems,
        _edit("management_admin.tf", "try(templatefile(", "(templatefile("),
    ),
    "user description": (
        lane_problems,
        _edit("management_admin.tf", '  name = "org-admin-operator"', '  name = "org-admin-operator"\n  path = "/x/"'),
    ),
    "user policy returns": (
        group_problems,
        lambda f: {
            **f,
            "management_admin.tf": f["management_admin.tf"]
            + 'resource "aws_iam_user_policy" "x" {\n  name = "x"\n  user = "u"\n  policy = "{}"\n}\n',
        },
    ),
    "second group policy": (
        group_problems,
        lambda f: {
            **f,
            "management_admin.tf": f["management_admin.tf"]
            + 'resource "aws_iam_group_policy" "other" {\n  name = "o"\n  group = "g"\n  policy = "{}"\n}\n',
        },
    ),
    "membership dropped": (
        group_problems,
        _edit("management_admin.tf", "aws_iam_group.org_admin_operators.name]", "]"),
    ),
    "group description": (
        lane_problems,
        _edit(
            "management_admin.tf",
            '  name = "agent-platform-org-admin-operators"',
            '  name = "agent-platform-org-admin-operators"\n  path = "/x/"',
        ),
    ),
    "self group attach verb": (
        sid_set_problems,
        _edit(_ADMIN, '"iam:PutGroupPolicy"', '"iam:PutGroupPolicy", "iam:AttachGroupPolicy"'),
    ),
    "trust without mfa": (
        trust_problems,
        _edit("organization_admin_trust.json.tftpl", "aws:MultiFactorAuthPresent", "aws:Other"),
    ),
    "trust other principal": (
        trust_problems,
        _edit("organization_admin_trust.json.tftpl", "user/org-admin-operator", "root"),
    ),
    "user policy widened": (trust_problems, _edit("assume_organization_admin.json.tftpl", "role/OrganizationAdmin", "role/*")),
    "member role widened": (trust_problems, _edit("assume_organization_admin.json.tftpl", "role/AccountAdmin", "role/*")),
    "invite widened": (
        sid_set_problems,
        _edit(_ADMIN, '"organizations:CancelHandshake"', '"organizations:CancelHandshake", "organizations:LeaveOrganization"'),
    ),
    "invite in org manage": (
        new_verb_problems,
        _edit(_ADMIN, '"organizations:TagResource"', '"organizations:TagResource", "organizations:Invite*"'),
    ),
    "cloudshell verb added": (
        grant_problems,
        _edit(_ADMIN, '"cloudshell:PutCredentials"', '"cloudshell:PutCredentials", "cloudshell:UploadFile"'),
    ),
    "operator-only verb": (
        grant_problems,
        _edit(_ADMIN, '"organizations:TagResource"', '"organizations:TagResource", "organizations:CloseAccount"'),
    ),
    "trust change granted": (
        grant_problems,
        _edit(_ADMIN, '"iam:PutRolePolicy"]', '"iam:PutRolePolicy", "iam:UpdateAssumeRolePolicy"]'),
    ),
    "delete verb": (
        grant_problems,
        _edit(_ADMIN, '"logs:PutMetricFilter"', '"logs:PutMetricFilter", "logs:DeleteMetricFilter"'),
    ),
    "service access shares a sid": (
        grant_problems,
        _edit(
            _ADMIN, '"organizations:UntagResource"', '"organizations:UntagResource", "organizations:EnableAWSServiceAccess"'
        ),
    ),
    "workload probe widened": (sid_set_problems, _edit(_ADMIN, "role/PlatformAdmin", "role/*")),
    "tfvars grant widened": (grant_problems, _edit(_ADMIN, '"ssm:GetParameter"', '["ssm:GetParameter", "ssm:PutParameter"]')),
    "tfvars write widened resource": (
        grant_problems,
        _edit(
            _ADMIN,
            '"Action": "ssm:PutParameter", "Resource": "arn:aws',
            '"Action": "ssm:PutParameter", "Resource": "*", "X": "arn:aws',
        ),
    ),
    "tfvars write trailing star": (
        grant_problems,
        _edit(_ADMIN, 'organization-tfvars"}\n  ]', 'organization-tfvars*"}\n  ]'),
    ),
    "account create widened": (
        sid_set_problems,
        _edit(
            _ADMIN,
            '"Action": "organizations:CreateAccount"',
            '"Action": ["organizations:CreateAccount", "organizations:CloseAccount"]',
        ),
    ),
    "root audit widened": (
        sid_set_problems,
        _edit(_ADMIN, '"Action": "sts:AssumeRoot"', '"Action": ["sts:AssumeRoot", "sts:AssumeRole"]'),
    ),
    "tfvars write widened verb": (
        sid_set_problems,
        _edit(_ADMIN, '"Action": "ssm:PutParameter"', '"Action": ["ssm:PutParameter", "ssm:DeleteParameter"]'),
    ),
    "root audit condition dropped": (
        new_verb_problems,
        _edit(
            _ADMIN,
            ', "Condition": {"StringEquals": {"sts:TaskPolicyArn": "' + ROOT_TASK + '"}}',
            "",
        ),
    ),
    "root audit second task policy": (
        new_verb_problems,
        _edit(_ADMIN, "root-task/IAMAuditRootUserCredentials", "root-task/IAMDeleteRootUserCredentials"),
    ),
    "move account dropped": (new_verb_problems, _edit(_ADMIN, ', "organizations:MoveAccount"', "")),
    "create account in org manage": (
        new_verb_problems,
        _edit(
            _ADMIN,
            '"organizations:TagResource", "organizations:UntagResource"',
            '"organizations:TagResource", "organizations:CreateAccount"',
        ),
    ),
    "assume root in org manage": (
        new_verb_problems,
        _edit(
            _ADMIN,
            '"organizations:TagResource", "organizations:UntagResource"',
            '"organizations:TagResource", "sts:AssumeRoot"',
        ),
    ),
    "sts wildcard in new sid": (
        new_verb_problems,
        _edit(
            _ADMIN,
            '"Sid": "TfvarsRead", "Effect": "Allow", "Action": "ssm:GetParameter"',
            '"Sid": "TfvarsRead", "Effect": "Allow", "Action": ["ssm:GetParameter", "sts:*"]',
        ),
    ),
    "organizations create wildcard in org manage": (
        new_verb_problems,
        _edit(
            _ADMIN,
            '"organizations:TagResource", "organizations:UntagResource"',
            '"organizations:TagResource", "organizations:Create*"',
        ),
    ),
    "ssm put wildcard in new sid": (
        new_verb_problems,
        _edit(
            _ADMIN,
            '"Sid": "TfvarsRead", "Effect": "Allow", "Action": "ssm:GetParameter"',
            '"Sid": "TfvarsRead", "Effect": "Allow", "Action": ["ssm:GetParameter", "ssm:Put*"]',
        ),
    ),
    "not action statement": (
        new_verb_problems,
        _edit(
            _ADMIN,
            '"Sid": "TfvarsRead", "Effect": "Allow", "Action": "ssm:GetParameter"',
            '"Sid": "TfvarsRead", "Effect": "Allow", "NotAction": "ssm:GetParameter"',
        ),
    ),
    "account create twice": (
        new_verb_problems,
        _edit(
            _ADMIN,
            '    {"Sid": "OrgTrustedAccessIam"',
            '    {"Sid": "AccountCreate", "Effect": "Allow", "Action": "organizations:CreateAccount", "Resource": "*"},\n'
            '    {"Sid": "OrgTrustedAccessIam"',
        ),
    ),
    "root audit missing": (new_verb_problems, _edit(_ADMIN, '"Sid": "RootAudit"', '"Sid": "RootAuditX"')),
    "tfvars write missing": (new_verb_problems, _edit(_ADMIN, '"Sid": "TfvarsWrite"', '"Sid": "TfvarsWriteX"')),
    "oversize": (
        grant_problems,
        _edit(_ADMIN, '"Version": "2012-10-17"', '"Version": "2012-10-17", "Pad": "' + "x" * 7000 + '"'),
    ),
    "refresh read dropped": (sid_set_problems, _edit(_ADMIN, '"s3:GetBucketAcl", ', "")),
    "log read dropped": (sid_set_problems, _edit(_ADMIN, '"logs:TestMetricFilter"', '"logs:Other"')),
    "extra placeholder": (template_syntax_problems, _edit(_ADMIN, "${region}", "${other}")),
    "template escape": (template_syntax_problems, _edit(_ADMIN, "${region}", "$${region}")),
}


@pytest.mark.parametrize("label", sorted(_REDS))
def test_red_case(label: str) -> None:
    predicate, mutate = _REDS[label]
    base = _read()
    mutated = mutate(base)
    assert mutated != base, f"red case {label!r} did not mutate anything"
    assert predicate(mutated) != [], f"red case {label!r} was not detected"


def test_every_organization_block_checks_the_account_before_any_write(tmp_path: Path) -> None:
    """rec-7724, rec-7725: outside the account a script names, or with any number but the caller's typed, it writes nothing."""
    for script in ENTRY_SCRIPTS:
        for n, world in enumerate((World(typed=OTHER), World(probe="present"), World(probe="AccessDenied"))):
            result = run_sitting(script, world, tmp_path / f"{script}-{n}")
            assert result.code != 0 and result.writes == [], f"{script}: {result.writes}"
    for script in MEMBER_SCRIPTS:
        for n, world in enumerate((World(SIT, OTHER, MANAGEMENT), World())):
            result = run_sitting(script, world, tmp_path / f"{script}-{n}")
            assert result.code != 0 and result.writes == [], f"{script}: {result.writes}"
    for script in FIRST_SCRIPTS:
        for n, world in enumerate((World(typed=OTHER, probe="present"), World())):
            result = run_sitting(script, world, tmp_path / f"{script}-{n}")
            assert result.code != 0 and result.writes == [], f"{script}: {result.writes}"
