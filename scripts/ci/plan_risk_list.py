#!/usr/bin/env python3
"""A Terraform plan's changes for the approver: every change by name, risky ones first.

Usage: plan_risk_list.py <plan.json>. Prints one line per change that acts (create, update, delete or replace): its address
with instance keys stripped, its type, its actions and, for a risky change, its labels. Never a value. Exit 1 when the
plan cannot be read.

A change is risky when it deletes or replaces anything, or when its type is in RISK_LABELS, the one table of types and
labels. A type the table does not hold is listed under its name with no label. The output depends on the plan JSON alone,
so the job that applies a plan can build the list again and compare it with the one the approver saw. Stdlib only.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    # Run as a file under python3 -I, from the repository root, which is then not on sys.path.
    sys.path.append(str(Path.cwd()))

from scripts.ci.terraform_plan_policy_rebuild import strip_instance_keys  # noqa: E402
from scripts.terraform_apply_guard import _INERT_ACTIONS, iter_resource_changes  # noqa: E402

DELETE = "delete"
ACCESS = "access and trust"
EXPIRY = "storage expiry"
VERSIONING = "versioning"
PUBLIC = "public access"
POLICY = "storage and topic policy"
TIMER = "timer"
ORDER = (DELETE, ACCESS, EXPIRY, VERSIONING, PUBLIC, POLICY, TIMER)

RISK_LABELS: dict[str, str] = {
    "aws_iam_access_key": ACCESS,
    "aws_iam_group": ACCESS,
    "aws_iam_group_membership": ACCESS,
    "aws_iam_group_policy": ACCESS,
    "aws_iam_group_policy_attachment": ACCESS,
    "aws_iam_instance_profile": ACCESS,
    "aws_iam_openid_connect_provider": ACCESS,
    "aws_iam_policy": ACCESS,
    "aws_iam_policy_attachment": ACCESS,
    "aws_iam_role": ACCESS,
    "aws_iam_role_policy": ACCESS,
    "aws_iam_role_policy_attachment": ACCESS,
    "aws_iam_user": ACCESS,
    "aws_iam_user_policy": ACCESS,
    "aws_iam_user_policy_attachment": ACCESS,
    "aws_lambda_function_url": ACCESS,
    "aws_lambda_permission": ACCESS,
    "aws_s3_bucket_lifecycle_configuration": EXPIRY,
    "aws_s3_bucket_versioning": VERSIONING,
    "aws_s3_account_public_access_block": PUBLIC,
    "aws_s3_bucket_public_access_block": PUBLIC,
    "aws_s3_bucket_policy": POLICY,
    "aws_sns_topic_policy": POLICY,
    "aws_sqs_queue_policy": POLICY,
    "aws_cloudwatch_event_rule": TIMER,
    "aws_cloudwatch_event_target": TIMER,
    "aws_scheduler_schedule": TIMER,
    "aws_scheduler_schedule_group": TIMER,
}

_ACTIONS = frozenset({"create", "update", "delete", "read", "no-op", "forget"})
_UNSAFE = re.compile(r"[^A-Za-z0-9_.\[\]*-]")


def _name(text: Any) -> str:
    return _UNSAFE.sub("?", str(text))[:256]


def labels(rtype: str, actions: list[Any]) -> list[str]:
    """The risk labels of one change, in ORDER; empty for a change that is not risky."""
    found = {DELETE} if "delete" in actions else set()
    if rtype in RISK_LABELS:
        found.add(RISK_LABELS[rtype])
    return [label for label in ORDER if label in found]


def risk_list(plan: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(risky lines, other lines) for every change that acts, each list sorted; risky lines sort by their first label."""
    risky: list[tuple[int, str]] = []
    other: list[str] = []
    for entry in iter_resource_changes(plan):
        change = entry.get("change") or {}
        actions = change.get("actions") or []
        if actions in _INERT_ACTIONS:
            continue
        rtype = str(entry.get("type", "?"))
        shown = ",".join(a if a in _ACTIONS else "?" for a in actions)
        line = f"- {_name(strip_instance_keys(str(entry.get('address', '?'))))} ({_name(rtype)}) [{shown}]"
        found = labels(rtype, actions)
        if found:
            risky.append((ORDER.index(found[0]), f"{line} -- {'; '.join(found)}"))
        else:
            other.append(line)
    return [line for _, line in sorted(risky)], sorted(other)


def render(plan: dict[str, Any]) -> str:
    risky, other = risk_list(plan)
    parts = [f"### Risky changes ({len(risky)})", "", *(risky or ["- none"]), ""]
    parts += [f"### Other changes ({len(other)})", "", *(other or ["- none"])]
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        plan = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        if not isinstance(plan, dict):
            raise ValueError
        text = render(plan)
    except Exception:
        print("plan_risk_list: the plan JSON cannot be read (detail not shown)", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
