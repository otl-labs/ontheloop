"""rec-7918: the management account's cost role reads spend and changes nothing, and the alerts cover every account.

Text tests over terraform/organization's cost_view.tf and its three policy templates (Decision 252's Updates). Every
predicate returns a problem list, so each red case drives the real predicate.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

import pytest

from tests.checks.iam_tf._platform_security_hcl import _attr, _resource_body, _resources, _strip_comments

_ROOT = Path(__file__).resolve().parents[3] / "terraform" / "organization"
_STAND_IN = "1" * 12
_ROLE_ARN = f"arn:aws:iam::{_STAND_IN}:role/agent-platform-org-cost-reader"
_READS = {
    "account:GetAccountInformation",
    "bcm-dashboards:GetDashboard",
    "bcm-dashboards:ListDashboards",
    "bcm-dashboards:ListTagsForResource",
    "billing:GetBillingData",
    "billing:GetBillingDetails",
    "billing:GetBillingView",
    "billing:GetBillingViewData",
    "billing:ListBillingViews",
    "budgets:DescribeBudgetActionsForAccount",
    "budgets:DescribeBudgetActionsForBudget",
    "budgets:ListTagsForResource",
    "budgets:ViewBudget",
    "ce:Describe*",
    "ce:Get*",
    "ce:List*",
    "consolidatedbilling:GetAccountBillingRole",
    "consolidatedbilling:ListLinkedAccounts",
    "invoicing:GetInvoicePDF",
    "invoicing:ListInvoiceSummaries",
}
_ADMIN_GRANT = {
    "CostReaderRole": (
        {
            "iam:CreateRole",
            "iam:GetRole",
            "iam:TagRole",
            "iam:ListRoleTags",
            "iam:PutRolePolicy",
            "iam:GetRolePolicy",
            "iam:ListRolePolicies",
            "iam:ListAttachedRolePolicies",
        },
        _ROLE_ARN,
    ),
    "MonthlyBudget": (
        {"budgets:ModifyBudget", "budgets:ViewBudget", "budgets:TagResource", "budgets:ListTagsForResource"},
        f"arn:aws:budgets::{_STAND_IN}:budget/agent-platform-org-monthly",
    ),
    "AnomalyAlertCreate": ({"ce:CreateAnomalyMonitor", "ce:CreateAnomalySubscription"}, "*"),
    "AnomalyAlertManage": (
        {
            "ce:GetAnomalyMonitors",
            "ce:GetAnomalySubscriptions",
            "ce:UpdateAnomalyMonitor",
            "ce:UpdateAnomalySubscription",
            "ce:TagResource",
            "ce:ListTagsForResource",
        },
        [f"arn:aws:ce::{_STAND_IN}:anomalymonitor/*", f"arn:aws:ce::{_STAND_IN}:anomalysubscription/*"],
    ),
}
_INLINE_LIMIT = 10_240
_IAM_RESOURCES = {
    "aws_iam_group.org_admin_operators",
    "aws_iam_group_policy.assume_cost_reader",
    "aws_iam_group_policy.assume_organization_admin",
    "aws_iam_organizations_features.this",
    "aws_iam_role.cost_reader",
    "aws_iam_role.org_security_trail_logs",
    "aws_iam_role.organization_admin",
    "aws_iam_role_policy.cost_reader",
    "aws_iam_role_policy.cost_view_admin",
    "aws_iam_role_policy.org_security_trail_logs",
    "aws_iam_role_policy.organization_admin_ops",
    "aws_iam_user.org_admin_operator",
    "aws_iam_user_group_membership.org_admin_operator",
}


def _read() -> dict[str, str]:
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted([*_ROOT.glob("*.tf"), *_ROOT.glob("*.tf.json")])}
    files.update({p.name: p.read_text(encoding="utf-8") for p in sorted((_ROOT / "policies").glob("*.json.tftpl"))})
    return files


def _statements(files: dict[str, str], name: str) -> list[dict]:
    text = files[f"{name}.json.tftpl"].replace("${account_id}", _STAND_IN).replace("${region}", "xx-xxxx-0")
    return json.loads(text)["Statement"]


def _actions(stmt: dict) -> list[str]:
    value = stmt["Action"]
    return [value] if isinstance(value, str) else list(value)


def reader_problems(files: dict[str, str]) -> list[str]:
    """The role's one policy is an exact list of reads; a managed policy, a write or a payment verb is a problem."""
    problems: list[str] = []
    stmts = _statements(files, "cost_reader")
    granted = [action for stmt in stmts for action in _actions(stmt)]
    if set(granted) != _READS or len(granted) != len(_READS):
        problems.append(f"the read list differs: {sorted(set(granted) ^ _READS)}")
    if any(set(stmt) != {"Sid", "Effect", "Action", "Resource"} or stmt["Effect"] != "Allow" for stmt in stmts):
        problems.append("a statement is not a plain Allow of named actions")
    held = [
        (rtype, name)
        for fname, text in files.items()
        if fname.endswith(".tf")
        for _, rtype, name in _resources(text)
        if rtype.startswith("aws_iam_role_polic") and "aws_iam_role.cost_reader" in (_resource_body(text, rtype, name) or "")
    ]
    if held != [("aws_iam_role_policy", "cost_reader")]:
        problems.append(f"the role holds other than its one inline policy: {held}")
    return problems


def way_in_problems(files: dict[str, str]) -> list[str]:
    """Only the operator's MFA sign-in may switch to the role, and that switch is the only thing the group gains."""
    problems: list[str] = []
    view = _strip_comments(files["cost_view.tf"])
    role = _resource_body(view, "aws_iam_role", "cost_reader") or ""
    if '/organization_admin_trust.json.tftpl"' not in (_attr(role, "assume_role_policy") or ""):
        problems.append("the role's trust is not the operator's MFA trust")
    if '"agent-platform-org-cost-reader"' not in view or _attr(role, "name") != "local.cost_reader_role_name":
        problems.append("the role is not agent-platform-org-cost-reader")
    if _statements(files, "assume_cost_reader") != [{"Effect": "Allow", "Action": "sts:AssumeRole", "Resource": _ROLE_ARN}]:
        problems.append("the group's second policy is not only sts:AssumeRole on the cost role")
    if len(re.findall(r"templatefile\(", view)) != len(re.findall(r"try\(templatefile\([^)]*\), local\.deny_\w+\)", view)):
        problems.append("a templatefile call sits outside try() with a fail-closed fallback")
    return problems


def admin_grant_problems(files: dict[str, str]) -> list[str]:
    problems: list[str] = []
    stmts = _statements(files, "cost_view_admin")
    if [stmt["Sid"] for stmt in stmts] != list(_ADMIN_GRANT):
        problems.append("OrganizationAdmin's cost grant holds other than its four Sids")
    for stmt in stmts:
        actions, resource = _ADMIN_GRANT.get(stmt["Sid"], (set(), None))
        plain = set(stmt) == {"Sid", "Effect", "Action", "Resource"} and stmt["Effect"] == "Allow"
        if not plain or set(_actions(stmt)) != actions or stmt["Resource"] != resource:
            problems.append(f"{stmt['Sid']} differs from its declared verbs and resource")
    inline = sum(
        len(json.dumps(_statements(files, name), separators=(",", ":"))) + 50
        for name in ("organization_admin", "cost_view_admin")
    )
    if inline >= _INLINE_LIMIT:
        problems.append(f"OrganizationAdmin's inline policies total {inline} characters")
    return problems


def other_grant_problems(files: dict[str, str]) -> list[str]:
    """The root's IAM resources are an exact list, so no attachment type can widen the group, the user or a role."""
    problems = [f"{name} is outside what these tests read" for name in files if name.endswith(".tf.json")]
    sources = {name: _strip_comments(text) for name, text in files.items() if name.endswith(".tf")}
    held = [f"{t}.{n}" for text in sources.values() for kind, t, n in _resources(text) if kind == "resource"]
    iam = [name for name in held if name.startswith("aws_iam_")]
    if set(iam) != _IAM_RESOURCES or len(iam) != len(_IAM_RESOURCES):
        problems.append(f"the root's IAM resources differ from the declared list: {sorted(set(iam) ^ _IAM_RESOURCES)}")
    for name, text in sources.items():
        problems += [f"{name} grants through {m}" for m in re.findall(r"\b(managed_policy_arns|inline_policy)\b", text)]
        if re.search(r"^\s*(resource|module)\s+[A-Za-z_]", text, re.M):
            problems.append(f"{name} has an unquoted block label, which these tests do not read")
        if re.search(r'^\s*module\s+"', text, re.M):
            problems.append(f"{name} declares a module, whose grants these tests do not read")
    return problems


def alert_problems(files: dict[str, str]) -> list[str]:
    """One budget and one service monitor, unfiltered, so an account is covered on the day it joins; no committed figure."""
    problems: list[str] = []
    view = _strip_comments(files["cost_view.tf"])
    budget = _resource_body(view, "aws_budgets_budget", "monthly") or ""
    if _attr(budget, "limit_amount") != "tostring(var.monthly_budget_usd)":
        problems.append("the budget amount does not come from the tfvars parameter")
    if re.search(r"cost_filter|filter_expression|account_id", budget):
        problems.append("the budget is narrowed to some accounts or services")
    alerts = re.findall(r'\{ type = "(\w+)", percent = (\d+) \}', view)
    if alerts != [("FORECASTED", "100"), ("ACTUAL", "85"), ("ACTUAL", "100")]:
        problems.append(f"the budget's alert points differ: {alerts}")
    monitor = _resource_body(view, "aws_ce_anomaly_monitor", "services") or ""
    if _attr(monitor, "monitor_dimension") != '"SERVICE"' or "monitor_specification" in monitor:
        problems.append("the anomaly monitor does not follow every service")
    subscription = _resource_body(view, "aws_ce_anomaly_subscription", "daily") or ""
    if "[tostring(var.monthly_budget_usd / 10)]" not in subscription:
        problems.append("the anomaly threshold does not follow the budget")
    if "var.alerts_email" not in budget or "var.alerts_email" not in subscription:
        problems.append("an alert does not go to the company alerts address")
    amount = re.search(r'variable "monthly_budget_usd" \{.*?\n\}', files["variables.tf"], re.S)
    if amount is None or "sensitive   = true" not in amount.group(0) or "default" in amount.group(0):
        problems.append("monthly_budget_usd is not a sensitive variable without a default")
    return problems


_PREDICATES = (reader_problems, way_in_problems, admin_grant_problems, other_grant_problems, alert_problems)


def test_cost_reader_sees_spend_and_changes_nothing() -> None:
    """rec-7918's acceptance node."""
    files = _read()
    assert reader_problems(files) == [] and way_in_problems(files) == []


@pytest.mark.parametrize("predicate", _PREDICATES, ids=lambda p: p.__name__)
def test_real_tree(predicate: Callable[[dict[str, str]], list[str]]) -> None:
    assert predicate(_read()) == []


def _block(resource_type: str, argument: str) -> str:
    return f'resource "{resource_type}" "x" {{\n  {argument}\n}}\nlocals {{'


_VIEW = "cost_view.tf"
_READER = "cost_reader.json.tftpl"
_GRANT = "cost_view_admin.json.tftpl"
_REDS: dict[str, tuple[Callable[[dict[str, str]], list[str]], str, str, str]] = {
    "write verb": (reader_problems, _READER, '"budgets:ViewBudget"', '"budgets:ViewBudget", "budgets:ModifyBudget"'),
    "every cost verb": (reader_problems, _READER, '"ce:Get*"', '"ce:*"'),
    "payment methods": (reader_problems, _READER, '"ce:Get*"', '"ce:Get*", "payments:ListPaymentPreferences"'),
    "tax settings": (reader_problems, _READER, '"ce:Get*"', '"ce:Get*", "tax:GetTaxRegistration"'),
    "everything but": (reader_problems, _READER, '"Sid": "BudgetsRead"', '"Sid": "BudgetsRead", "NotResource": "x"'),
    "managed policy": (
        reader_problems,
        _VIEW,
        "locals {",
        'resource "aws_iam_role_policy_attachment" "x" {\n  role = aws_iam_role.cost_reader.name\n}\nlocals {',
    ),
    "trust not the operator's": (way_in_problems, _VIEW, "organization_admin_trust.json", "assume_cost_reader.json"),
    "switch to any role": (way_in_problems, "assume_cost_reader.json.tftpl", "agent-platform-org-cost-reader", "*"),
    "template outside try": (way_in_problems, _VIEW, "try(templatefile(", "(templatefile("),
    "admin may delete": (admin_grant_problems, _GRANT, '"iam:CreateRole"', '"iam:CreateRole", "iam:DeleteRole"'),
    "admin may change trust": (admin_grant_problems, _GRANT, '"iam:TagRole"', '"iam:UpdateAssumeRolePolicy"'),
    "admin on every role": (admin_grant_problems, _GRANT, "role/agent-platform-org-cost-reader", "role/*"),
    "oversize": (admin_grant_problems, "organization_admin.json.tftpl", '"Sid": "OrgRead"', f'"Sid": "{"x" * 9000}"'),
    "managed policy on the group": (
        other_grant_problems,
        _VIEW,
        "locals {",
        _block("aws_iam_group_policy_attachment", "group = aws_iam_group.org_admin_operators.name"),
    ),
    "managed policy on the user": (
        other_grant_problems,
        _VIEW,
        "locals {",
        _block("aws_iam_user_policy_attachment", "user = aws_iam_user.org_admin_operator.name"),
    ),
    "managed policy on several": (
        other_grant_problems,
        _VIEW,
        "locals {",
        _block("aws_iam_policy_attachment", "groups = [aws_iam_group.org_admin_operators.name]"),
    ),
    "exclusive attachments": (
        other_grant_problems,
        _VIEW,
        "locals {",
        _block("aws_iam_group_policy_attachments_exclusive", "group_name = aws_iam_group.org_admin_operators.name"),
    ),
    "third admin policy": (
        other_grant_problems,
        _VIEW,
        "locals {",
        _block("aws_iam_role_policy", "role = aws_iam_role.organization_admin.name"),
    ),
    "managed policies in the role": (
        other_grant_problems,
        _VIEW,
        'resource "aws_iam_role" "cost_reader" {',
        'resource "aws_iam_role" "cost_reader" {\n  managed_policy_arns = ["x"]',
    ),
    "unquoted labels": (other_grant_problems, _VIEW, "locals {", "resource aws_iam_user_policy_attachment x {\n}\nlocals {"),
    "admin NotAction": (admin_grant_problems, _GRANT, '"Sid": "MonthlyBudget"', '"Sid": "MonthlyBudget", "NotAction": "x"'),
    "module": (other_grant_problems, _VIEW, "locals {", 'module "x" {\n  source = "./x"\n}\nlocals {'),
    "JSON source": (other_grant_problems, "extra.tf.json", "", "{}"),
    "one account's budget": (alert_problems, _VIEW, '  limit_unit   = "USD"', '  limit_unit   = "USD"\n  cost_filter {}'),
    "committed figure": (alert_problems, _VIEW, "tostring(var.monthly_budget_usd)", '"100"'),
    "alert point dropped": (alert_problems, _VIEW, '{ type = "ACTUAL", percent = 85 }', '{ type = "ACTUAL", percent = 99 }'),
    "amount not hidden": (
        alert_problems,
        "variables.tf",
        "type        = number\n  sensitive   = true",
        "type        = number",
    ),
}


@pytest.mark.parametrize("label", sorted(_REDS))
def test_red_case(label: str) -> None:
    predicate, file, old, new = _REDS[label]
    base = _read()
    mutated = {**base, file: base.get(file, "").replace(old, new, 1)}
    assert mutated != base, f"red case {label!r} did not mutate anything"
    assert predicate(mutated) != [], f"red case {label!r} was not detected"
