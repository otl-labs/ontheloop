"""rec-7975: the management account's trail is the Organization's trail, so a member's activity is logged out of its reach."""

from __future__ import annotations

import fnmatch
import json
import re
from typing import Callable

import pytest

from tests.checks.iam_tf._organization_admin_grant import read_root
from tests.checks.iam_tf._platform_security_hcl import _attr, _resource_body, _resources, _strip_comments

_PREFIX = '"${aws_s3_bucket.org_security_trail.arn}/AWSLogs/${aws_organizations_organization.this.id}/*"'
_ROLE = "role/aws-service-role/cloudtrail.amazonaws.com/AWSServiceRoleForCloudTrail"
_ADMIN = "organization_admin.json.tftpl"


def _grants(files: dict[str, str]) -> dict[str, dict]:
    return {s["Sid"]: s for s in json.loads(files[_ADMIN])["Statement"]}


def trail_problems(files: dict[str, str]) -> list[str]:
    text = files["trail.tf"]
    trail = _strip_comments(_resource_body(text, "aws_cloudtrail", "org_security") or "")
    problems = []
    if _attr(trail, "is_organization_trail") != "true":
        problems.append("the trail covers the management account only")
    if [n for f, t in files.items() if f.endswith(".tf") for _, r, n in _resources(t) if r == "aws_cloudtrail"] != [
        "org_security"
    ]:
        problems.append("the root declares other than the one trail")
    if "aws_organizations_organization.this," not in trail or "aws_s3_bucket_policy.org_security_trail," not in trail:
        problems.append("the trail does not wait for the trusted access and the bucket policy")
    wait = _strip_comments(
        _resource_body(files["management_admin.tf"], "terraform_data", "organization_admin_grant_settles") or ""
    )
    org = _strip_comments(_resource_body(files["organization.tf"], "aws_organizations_organization", "this") or "")
    if (
        _attr(wait, "input") != "aws_iam_role_policy.organization_admin_ops.id"
        or "terraform_data.organization_admin_grant_settles" not in org
    ):
        problems.append("the trusted access does not wait for the grant it needs")
    policy = _strip_comments(_resource_body(text, "aws_s3_bucket_policy", "org_security_trail") or "")
    write = re.search(r'Sid\s*=\s*"OrgSecurityTrailOrganizationWrite".*?\n      \},', policy, re.S)
    body = write.group(0) if write else ""
    if _attr(body, "Resource") != _PREFIX or _attr(body, "Action") != '"s3:PutObject"' or _attr(body, "Effect") != '"Allow"':
        problems.append("the bucket does not take exactly the Organization's prefix")
    if '"aws:SourceArn" = local.org_security_trail_arn' not in body or "cloudtrail.amazonaws.com" not in body:
        problems.append("the Organization's prefix takes writes from something other than this trail")
    return problems


def grant_problems(files: dict[str, str]) -> list[str]:
    by_sid = _grants(files)
    problems = []
    for sid, key, services in (
        ("OrgTrustedAccessIam", "organizations:ServicePrincipal", ["cloudtrail.amazonaws.com", "iam.amazonaws.com"]),
        ("OrgServiceLinkedRole", "iam:AWSServiceName", ["cloudtrail.amazonaws.com", "organizations.amazonaws.com"]),
    ):
        if by_sid.get(sid, {}).get("Condition") != {"StringEquals": {key: services}}:
            problems.append(f"{sid} names other than its two services")
    role = by_sid.get("OrgTrailRoleRead", {})
    if role.get("Action") != "iam:GetRole" or not str(role.get("Resource")).endswith(f":{_ROLE}"):
        problems.append("OrgTrailRoleRead is not iam:GetRole on CloudTrail's own role")
    log = by_sid.get("OrgLogRead", {})
    if log.get("Action") != ["logs:FilterLogEvents", "logs:StartQuery"] or not str(log.get("Resource")).endswith(
        ":log-group:agent-platform-org-security-cloudtrail*"
    ):
        problems.append("OrgLogRead is not the two log reads on the trail's own log group")
    every = {a for s in by_sid.values() for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])}
    for verb in (
        "organizations:DisableAWSServiceAccess",
        "organizations:RegisterDelegatedAdministrator",
        "iam:DeleteServiceLinkedRole",
        "cloudtrail:StopLogging",
        "cloudtrail:DeleteTrail",
        "logs:DeleteLogGroup",
        "logs:DeleteLogStream",
        "logs:DeleteRetentionPolicy",
    ):
        if any(fnmatch.fnmatch(verb.lower(), a.lower()) for a in every):
            problems.append(f"OrganizationAdmin may call {verb}")
    return problems


def test_the_management_trail_is_an_organization_trail() -> None:
    assert trail_problems(read_root()) == []


def test_the_admin_role_may_turn_it_on_and_never_off() -> None:
    assert grant_problems(read_root()) == []


def _edit(file: str, old: str, new: str) -> Callable[[dict[str, str]], dict[str, str]]:
    return lambda files: files | {file: files[file].replace(old, new, 1)}


_REDS = {
    "one account only": (
        trail_problems,
        _edit("trail.tf", "is_organization_trail         = true", "is_organization_trail         = false"),
    ),
    "organization prefix dropped": (trail_problems, _edit("trail.tf", "${aws_organizations_organization.this.id}/*", "*")),
    "any trail may write": (
        trail_problems,
        lambda files: files | {"trail.tf": files["trail.tf"].replace('"aws:SourceArn" = local.org_security_trail_arn', "")},
    ),
    "no wait for trusted access": (trail_problems, _edit("trail.tf", "    aws_organizations_organization.this,\n", "")),
    "no wait for the grant": (
        trail_problems,
        _edit("organization.tf", "  depends_on = [terraform_data.organization_admin_grant_settles]\n", ""),
    ),
    "trusted access wait commented out": (
        trail_problems,
        _edit("trail.tf", "    aws_organizations_organization.this,\n", "    # aws_organizations_organization.this,\n"),
    ),
    "grant wait commented out": (
        trail_problems,
        _edit("organization.tf", "  depends_on = [terraform_data", "  # depends_on = [terraform_data"),
    ),
    "second trail": (trail_problems, _edit("trail.tf", "", 'resource "aws_cloudtrail" "other" {\n}\n')),
    "trusted access widened": (
        grant_problems,
        _edit(_ADMIN, '"iam.amazonaws.com"]', '"iam.amazonaws.com", "sso.amazonaws.com"]'),
    ),
    "turn-off granted": (
        grant_problems,
        _edit(_ADMIN, '"organizations:MoveAccount"', '"organizations:MoveAccount", "organizations:DisableAWSServiceAccess"'),
    ),
    "turn-off granted by wildcard": (
        grant_problems,
        _edit(_ADMIN, '"organizations:MoveAccount"', '"organizations:MoveAccount", "organizations:Disable*"'),
    ),
    "log deletes granted by wildcard": (
        grant_problems,
        _edit(_ADMIN, '"logs:PutMetricFilter"', '"logs:PutMetricFilter", "logs:*"'),
    ),
    "trail stop granted": (
        grant_problems,
        _edit(_ADMIN, '"cloudtrail:StartLogging"', '"cloudtrail:StartLogging", "cloudtrail:Stop*"'),
    ),
    "every log group readable": (grant_problems, _edit(_ADMIN, "log-group:agent-platform-org-security-cloudtrail*", "*")),
}


@pytest.mark.parametrize("label", sorted(_REDS))
def test_red_case(label: str) -> None:
    predicate, mutate = _REDS[label]
    files = read_root()
    changed = mutate(files)
    assert changed != files, f"{label!r} changed nothing"
    assert predicate(changed) != [], f"{label!r} was not detected"
