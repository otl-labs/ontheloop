"""Predicates over the admin lane of terraform/organization, for test_organization_admin_grant.py; each returns problems."""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path

from tests.checks.iam_tf._platform_security_hcl import _attr, _resource_body, _resources, _strip_comments

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ROOT = _REPO_ROOT / "terraform" / "organization"
_TEMPLATES = ("organization_admin", "organization_admin_trust", "assume_organization_admin")
_CLOUDSHELL = {
    "cloudshell:CreateEnvironment",
    "cloudshell:CreateSession",
    "cloudshell:GetEnvironmentStatus",
    "cloudshell:StartEnvironment",
    "cloudshell:StopEnvironment",
    "cloudshell:PutCredentials",
    "cloudshell:DescribeEnvironments",
}
_OPERATOR_ONLY = (
    "organizations:DeleteOrganization",
    "organizations:RemoveAccountFromOrganization",
    "organizations:CloseAccount",
    "organizations:LeaveOrganization",
    "organizations:DeletePolicy",
    "organizations:DeleteOrganizationalUnit",
    "iam:UpdateAssumeRolePolicy",
    "iam:CreateAccessKey",
    "cloudtrail:StopLogging",
    "cloudtrail:DeleteTrail",
    "cloudtrail:*",
)
_STAND_IN = "1" * 12
_TFVARS_ARN = f"arn:aws:ssm:xx-xxxx-0:{_STAND_IN}:parameter/secret/agent-platform-terraform-organization-tfvars"
ROOT_TASK = "arn:aws:iam::aws:policy/root-task/IAMAuditRootUserCredentials"
_PINNED = {
    "AccountCreate": "organizations:CreateAccount",
    "AccountInvite": "organizations:InviteAccountToOrganization",
    "RootAudit": "sts:AssumeRoot",
    "TfvarsWrite": "ssm:PutParameter",
}
_TOTAL_LIMIT = 10_240
_OPS_LIMIT = 7_000


def read_root() -> dict[str, str]:
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted(_ROOT.glob("*.tf"))}
    files.update({f"{n}.json.tftpl": (_ROOT / "policies" / f"{n}.json.tftpl").read_text(encoding="utf-8") for n in _TEMPLATES})
    return files


def _rendered(text: str) -> str:
    return text.replace("${account_id}", _STAND_IN).replace("${region}", "xx-xxxx-0")


def _statements(files: dict[str, str], name: str = "organization_admin") -> list[dict]:
    return json.loads(_rendered(files[f"{name}.json.tftpl"]))["Statement"]


def _actions(stmt: dict) -> list[str]:
    value = stmt.get("Action", [])
    return [value] if isinstance(value, str) else list(value)


def _compact(text: str) -> str:
    return json.dumps(json.loads(_rendered(text)), separators=(",", ":"))


def lane_problems(files: dict[str, str]) -> list[str]:
    problems: list[str] = []
    tf = {n: t for n, t in files.items() if n.endswith(".tf")}
    resources = [(t, n, name) for n, text in tf.items() for _, t, name in _resources(text)]
    for rtype, _, name in resources:
        if rtype in ("aws_iam_access_key", "aws_iam_user_login_profile", "aws_iam_virtual_mfa_device"):
            problems.append(f"forbidden resource {rtype}.{name}")
    for name, text in files.items():
        if name.endswith(".json.tftpl") and re.search(r"CreateAccessKey|CreateLoginProfile|CreateVirtualMFADevice", text):
            problems.append(f"{name}: an access-key or login verb")
        if name.endswith(".json.tftpl") and re.search(r'"iam:\*"', text):
            problems.append(f"{name}: an iam:* grant")
    admin = _strip_comments(files["management_admin.tf"])
    calls = re.findall(r"templatefile\(", admin)
    guarded = re.findall(
        r"try\(templatefile\(\"\$\{path\.module\}/policies/\w+\.json\.tftpl\", [^)]*\), local\.(\w+)\)", admin
    )
    if len(calls) != 3 or sorted(guarded) != ["deny_all_policy_json", "deny_all_policy_json", "deny_assume_trust_json"]:
        problems.append("every templatefile call must sit in try() with its fail-closed fallback")
    for local, needle in (("deny_all_policy_json", '"Deny"'), ("deny_assume_trust_json", "sts:AssumeRole")):
        m = re.search(rf"{local}\s*=\s*jsonencode\(.*?\n  \}}\)", admin, re.S)
        if m is None or needle not in m.group(0):
            problems.append(f"fallback {local} is not a Deny")
    if '"*"' not in re.search(r"deny_assume_trust_json\s*=.*?\n  \}\)", admin, re.S).group(0):  # type: ignore[union-attr]
        problems.append("the trust fallback does not name every principal")
    for rtype, rname in (
        ("aws_iam_user", "org_admin_operator"),
        ("aws_iam_group", "org_admin_operators"),
        ("aws_iam_role", "organization_admin"),
    ):
        body = _resource_body(admin, rtype, rname) or ""
        for banned in ("description", "path", "permissions_boundary"):
            if _attr(body, banned) is not None:
                problems.append(f"{rtype}.{rname} sets {banned}")
    return problems


def group_problems(files: dict[str, str]) -> list[str]:
    """Amendment 2: the user's only grant is group agent-platform-org-admin-operators, never a user policy."""
    problems: list[str] = []
    admin = _strip_comments(files["management_admin.tf"])
    resources = [(t, n, name) for n, text in files.items() if n.endswith(".tf") for _, t, name in _resources(text)]
    if any(rtype == "aws_iam_user_policy" for rtype, _, _ in resources):
        problems.append("the root declares an aws_iam_user_policy (banned in every root; the grant goes through the group)")
    group_policies = [name for rtype, _, name in resources if rtype == "aws_iam_group_policy"]
    policy = _resource_body(admin, "aws_iam_group_policy", "assume_organization_admin") or ""
    if group_policies != ["assume_organization_admin"] or _attr(policy, "name") != '"AssumeOrganizationAdmin"':
        problems.append("the group does not hold exactly the one AssumeOrganizationAdmin policy")
    if _attr(policy, "group") != "aws_iam_group.org_admin_operators.name":
        problems.append("the group policy is not on group agent-platform-org-admin-operators")
    group = _resource_body(admin, "aws_iam_group", "org_admin_operators") or ""
    if _attr(group, "name") != '"agent-platform-org-admin-operators"':
        problems.append("the group is not agent-platform-org-admin-operators")
    member = _resource_body(admin, "aws_iam_user_group_membership", "org_admin_operator") or ""
    if _attr(member, "user") != "aws_iam_user.org_admin_operator.name" or "aws_iam_group.org_admin_operators.name" not in (
        _attr(member, "groups") or ""
    ):
        problems.append("one aws_iam_user_group_membership must name the user and the group")
    return problems


def trust_problems(files: dict[str, str]) -> list[str]:
    trust = json.loads(_rendered(files["organization_admin_trust.json.tftpl"]))["Statement"]
    problems = []
    if len(trust) != 1 or trust[0].get("Effect") != "Allow":
        return ["the trust holds other than one Allow statement"]
    if trust[0]["Principal"] != {"AWS": f"arn:aws:iam::{_STAND_IN}:user/org-admin-operator"}:
        problems.append("the trust admits other than the org-admin-operator user")
    if trust[0].get("Condition") != {"Bool": {"aws:MultiFactorAuthPresent": "true"}}:
        problems.append("the trust does not require aws:MultiFactorAuthPresent true")
    user = json.loads(_rendered(files["assume_organization_admin.json.tftpl"]))["Statement"]
    if user != [
        {"Effect": "Allow", "Action": "sts:AssumeRole", "Resource": f"arn:aws:iam::{_STAND_IN}:role/OrganizationAdmin"},
        {"Effect": "Allow", "Action": "sts:AssumeRole", "Resource": "arn:aws:iam::*:role/AccountAdmin"},
    ]:
        problems.append("the user's policy is not only sts:AssumeRole on OrganizationAdmin and a member's AccountAdmin")
    return problems


def grant_problems(files: dict[str, str]) -> list[str]:
    stmts = _statements(files)
    by_sid = {s["Sid"]: s for s in stmts}
    problems = []
    if set(_actions(by_sid.get("CloudShellUse", {}))) != _CLOUDSHELL or len(_actions(by_sid["CloudShellUse"])) != 7:
        problems.append("CloudShellUse is not exactly its seven verbs")
    every = [a for s in stmts if s["Effect"] == "Allow" for a in _actions(s)]
    for verb in _OPERATOR_ONLY:
        if verb in every:
            problems.append(f"OrganizationAdminOps grants operator-only {verb}")
    for action in every:
        if re.search(r":Delete", action) and action != "s3:DeleteObject":
            problems.append(f"a Delete verb outside the state lock object: {action}")
    deletes = [s for s in stmts if "s3:DeleteObject" in _actions(s)]
    if [s["Sid"] for s in deletes] != ["StateObjects"] or any("tflock" not in "".join(s["Resource"]) for s in deletes):
        problems.append("s3:DeleteObject is not confined to StateObjects and the .tflock object")
    enable = by_sid.get("OrgTrustedAccessIam", {})
    if _actions(enable) != ["organizations:EnableAWSServiceAccess"] or "organizations:ServicePrincipal" not in json.dumps(
        enable.get("Condition")
    ):
        problems.append("EnableAWSServiceAccess does not sit alone under its service condition")
    if any("organizations:EnableAWSServiceAccess" in _actions(s) for s in stmts if s["Sid"] != "OrgTrustedAccessIam"):
        problems.append("EnableAWSServiceAccess sits outside its own Sid")
    ssm = by_sid.get("TfvarsRead", {})
    if _actions(ssm) != ["ssm:GetParameter"] or not re.fullmatch(
        rf"arn:aws:ssm:xx-xxxx-0:{_STAND_IN}:parameter/secret/agent-platform-terraform-organization-tfvars",
        ssm.get("Resource", ""),
    ):
        problems.append("the SSM grant is not ssm:GetParameter alone on the one literal parameter ARN")
    write = by_sid.get("TfvarsWrite", {})
    if write.get("Resource") != _TFVARS_ARN or "Condition" in write:
        problems.append("TfvarsWrite is not on the one literal parameter ARN, unconditioned")
    if any(a.startswith("iam:") and a.endswith("AssumeRolePolicy") for a in every):
        problems.append("a trust change is granted")
    ops = len(_compact(files["organization_admin.json.tftpl"]))
    if ops >= _OPS_LIMIT:
        problems.append(f"OrganizationAdminOps is {ops} characters, over {_OPS_LIMIT}")
    total = ops + sum(
        len(m.group(0))
        for m in re.finditer(
            r"aws_iam_role_policy\"\s+\"(?!organization_admin_ops)\w+\"[^}]*role\s*=\s*aws_iam_role\.organization_admin",
            "".join(files.values()),
        )
    )
    if total >= _TOTAL_LIMIT:
        problems.append(f"the role's inline policies total {total} characters")
    return problems


def sid_set_problems(files: dict[str, str]) -> list[str]:
    """Each Sid's actions equal its declared write or refresh-read set, so a missing refresh read is red."""
    expected = {
        "OrgRead": {"organizations:Describe*", "organizations:List*"},
        "RootFeatures": {
            "iam:EnableOrganizationsRootCredentialsManagement",
            "iam:EnableOrganizationsRootSessions",
            "iam:ListOrganizationsFeatures",
            "iam:GetAccountSummary",
        },
        "OrgSecurityTrailRead": {
            "cloudtrail:GetTrail",
            "cloudtrail:GetTrailStatus",
            "cloudtrail:DescribeTrails",
            "cloudtrail:GetEventSelectors",
            "cloudtrail:GetInsightSelectors",
            "cloudtrail:ListTags",
        },
        "LogsRead": {"logs:DescribeLogGroups", "logs:DescribeMetricFilters", "logs:TestMetricFilter", "logs:GetQueryResults"},
        "OrgLogRead": {"logs:FilterLogEvents", "logs:StartQuery"},
        "OrgTrailRoleRead": {"iam:GetRole"},
        "AlarmRead": {"cloudwatch:DescribeAlarms", "cloudwatch:GetMetricStatistics"},
        "TopicSubscriptionRead": {"sns:ListTopics", "sns:GetSubscriptionAttributes"},
        "StateObjects": {"s3:GetObject", "s3:PutObject", "s3:DeleteObject"},
        "DeliveryRolePass": {"iam:PassRole"},
        "SelfUser": {
            "iam:GetUser",
            "iam:TagUser",
            "iam:ListUserTags",
            "iam:GetUserPolicy",
            "iam:ListUserPolicies",
            "iam:ListAttachedUserPolicies",
            "iam:ListGroupsForUser",
        },
        "SelfGroup": {
            "iam:GetGroup",
            "iam:GetGroupPolicy",
            "iam:ListGroupPolicies",
            "iam:ListAttachedGroupPolicies",
            "iam:PutGroupPolicy",
            "iam:AddUserToGroup",
        },
        "AccountCreate": {"organizations:CreateAccount"},
        "AccountInvite": {"organizations:InviteAccountToOrganization", "organizations:CancelHandshake"},
        "RootAudit": {"sts:AssumeRoot"},
        "TfvarsWrite": {"ssm:PutParameter"},
        "WorkloadRoleProbe": {"iam:GetRole"},
        "SelfRole": {
            "iam:GetRole",
            "iam:TagRole",
            "iam:ListRoleTags",
            "iam:GetRolePolicy",
            "iam:ListRolePolicies",
            "iam:ListAttachedRolePolicies",
            "iam:PutRolePolicy",
        },
    }
    by_sid = {s["Sid"]: s for s in _statements(files)}
    problems = []
    for sid, actions in expected.items():
        got = _actions(by_sid.get(sid, {}))
        if set(got) != actions or len(got) != len(actions):
            problems.append(f"{sid} actions differ from its declared set")
    if by_sid.get("WorkloadRoleProbe", {}).get("Resource") != f"arn:aws:iam::{_STAND_IN}:role/PlatformAdmin":
        problems.append("WorkloadRoleProbe is not confined to role/PlatformAdmin")
    bucket = set(_actions(by_sid.get("BucketManage", {})))
    for refresh in ("s3:GetBucketAcl", "s3:GetBucketPolicy", "s3:GetBucketOwnershipControls", "s3:GetBucketTagging"):
        if refresh not in bucket:
            problems.append(f"BucketManage lacks the refresh read {refresh}")
    return problems


def new_verb_problems(files: dict[str, str]) -> list[str]:
    """PR 1 of PLAN-sit-account: the account-creation, root-audit and tfvars-write verbs sit only in their pinned Sids."""
    stmts = _statements(files)
    by_sid = {s["Sid"]: s for s in stmts}
    problems = []
    for sid in _PINNED:
        if [s["Sid"] for s in stmts].count(sid) != 1:
            problems.append(f"{sid} must appear exactly once")
    if any("NotAction" in s for s in stmts if s["Effect"] == "Allow"):
        problems.append("an Allow statement uses NotAction")
    condition = by_sid.get("RootAudit", {}).get("Condition")
    if condition != {"StringEquals": {"sts:TaskPolicyArn": ROOT_TASK}}:
        problems.append("RootAudit's Condition is not exactly StringEquals sts:TaskPolicyArn on IAMAuditRootUserCredentials")
    if "organizations:MoveAccount" not in _actions(by_sid.get("OrgManage", {})):
        problems.append("organizations:MoveAccount is not in OrgManage")
    for sid, verb in _PINNED.items():
        for stmt in stmts:
            if stmt["Effect"] != "Allow" or stmt["Sid"] == sid:
                continue
            if any(fnmatch.fnmatchcase(verb.lower(), a.lower()) for a in _actions(stmt)):
                problems.append(f"{stmt['Sid']} grants {verb}, which only {sid} may")
    return problems


def template_syntax_problems(files: dict[str, str]) -> list[str]:
    problems = []
    for name in _TEMPLATES:
        text = files[f"{name}.json.tftpl"]
        if set(re.findall(r"\$\{(\w+)\}", text)) - {"account_id", "region"}:
            problems.append(f"{name}: a placeholder other than account_id and region")
        if "$${" in text or "%{" in text:
            problems.append(f"{name}: a template escape or directive")
    return problems
