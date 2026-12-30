#!/usr/bin/env python3
"""Alert once on every terraform/personal difference made outside Terraform (rec-4631); it never turns the record red.

A difference is a resource_drift entry whose attributes differ, null and empty counting as equal. Three kinds are routine:
the attributes a code deploy moves on a Lambda, a role's own copy of its inline policies while it equals the policies
Terraform manages for that role, and an alarm's metric queries when only an unset period reads back as 0. Everything else
alerts, an entry the check cannot read included. The metric goes first and the private seen object last, so a failed run
alerts again. The log carries attribute names and addresses without instance keys, never a value or a digest (Decision 238
cl.4).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from scripts.ci.plan_names_core import normalise_address

CODE_DEPLOY_ATTRIBUTES = frozenset({"code_sha256", "last_modified", "source_code_hash", "source_code_size"})

SEEN_URI = "s3://agent-platform-data-lake/convergence/personal/seen-drift.json"
NAMESPACE, METRIC = "AgentPlatform/ConvergenceHealth", "UnexpectedDriftFound"
# The job's own role may write the seen list and not put a metric; the profile's role is the reverse.
JOB_CREDENTIALS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")


def _bare(value: Any) -> Any:
    """The value without null or empty members; an empty value is None."""
    if isinstance(value, dict):
        value = {k: b for k, v in value.items() if (b := _bare(v)) is not None}
    elif isinstance(value, list):
        value = [_bare(v) for v in value]
    return None if value in ("", [], {}) else value


def _policies(rows: list[dict[str, Any]]) -> list[str]:
    return sorted(json.dumps([row["name"], json.loads(row["policy"])], sort_keys=True) for row in rows)


def _managed_policies(module: dict[str, Any], role: str) -> list[dict[str, Any]]:
    rows = [r["values"] for r in module.get("resources", []) if r["type"] == "aws_iam_role_policy"]
    rows = [row for row in rows if row["role"] == role]
    return rows + [row for child in module.get("child_modules", []) for row in _managed_policies(child, role)]


def _queries(rows: list[dict[str, Any]]) -> list[str]:
    """An alarm's metric queries in any order, their own period of 0 read as unset: CloudWatch accepts no period below 1."""
    unset = ({**row, "period": None} if type(row["period"]) is int and row["period"] == 0 else row for row in rows)
    return sorted(json.dumps(_bare(row), sort_keys=True) for row in unset)


def _routine(entry: dict[str, Any], plan: dict[str, Any]) -> frozenset[str]:
    """The attribute names of this entry that a routine change explains."""
    if entry["type"] == "aws_lambda_function":
        return CODE_DEPLOY_ATTRIBUTES
    if entry["type"] == "aws_iam_role":
        role = entry["change"]["after"]
        managed = _managed_policies(plan["prior_state"]["values"]["root_module"], role["name"])
        if _policies(role["inline_policy"]) == _policies(managed):
            return frozenset({"inline_policy"})
    if entry["type"] == "aws_cloudwatch_metric_alarm":
        change = entry["change"]
        if _queries(change["before"]["metric_query"]) == _queries(change["after"]["metric_query"]):
            return frozenset({"metric_query"})
    return frozenset()


def _update(address: str, names: set[str], after: dict[str, Any]) -> tuple[Any, str]:
    return [address, {n: after.get(n) for n in names}], f"{normalise_address(address)}: {', '.join(sorted(names))}"


def unexpected_drift(plan: dict[str, Any]) -> dict[str, str]:
    """Digest to "address: attribute names" of each difference no routine change explains. Raises on a non-plan."""
    entries = plan.get("resource_drift", []) if isinstance(plan, dict) else None
    if not isinstance(entries, list) or "format_version" not in plan:
        raise ValueError("not a Terraform plan")
    found = {}
    for entry in entries:
        subject, label = entry, "an entry the check cannot read"
        try:
            change, address = entry["change"], entry["address"]
            if change["actions"] == ["update"]:
                before, after = change["before"], change["after"]
                names = {n for n in {*before, *after} if _bare(before.get(n)) != _bare(after.get(n))}
                if names:
                    subject, label = _update(address, names, after)  # what is alerted if a routine rule cannot read the entry
                    names -= _routine(entry, plan)
                if not names:
                    continue
                subject, label = _update(address, names, after)
            else:
                subject, label = [address, change["actions"]], f"{normalise_address(address)}: {'/'.join(change['actions'])}"
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        found[hashlib.sha256(json.dumps(subject, sort_keys=True).encode()).hexdigest()] = label
    return found


def _aws(*args: str, stdin: str | None = None, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["aws", *args], input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, env=env
    ).stdout


def _read_seen() -> dict[str, str] | None:
    """The differences already alerted, or None when the object does not exist. Any other read error raises."""
    try:
        return json.loads(_aws("s3", "cp", SEEN_URI, "-"))
    except subprocess.CalledProcessError as exc:
        if "404" in exc.stderr or "NoSuchKey" in exc.stderr:
            return None
        raise


def main(plan_path: str) -> int:
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    found = unexpected_drift(plan)
    try:
        seen = _read_seen()
        new = found.keys() - (seen or {}).keys()
        for digest, label in sorted(found.items(), key=lambda item: item[1]):
            print(f"{'::warning::New' if digest in new else 'Known'} change made outside Terraform: {label}")
        routine = len(plan.get("resource_drift", [])) - len(found)
        note = "" if seen is not None else ", no earlier list"
        print(f"Unexpected drift: {len(found)}, new: {len(new)}, routine: {routine}{note}")
        if new or seen is None:
            value = ["--namespace", NAMESPACE, "--metric-name", METRIC, "--value", str(max(1, len(new))), "--unit", "Count"]
            branch_role = os.environ.copy()
            for name in JOB_CREDENTIALS:
                branch_role.pop(name, None)
            _aws("cloudwatch", "put-metric-data", "--profile", "drift-alert", *value, env=branch_role)
        if found != seen:
            _aws("s3", "cp", "-", SEEN_URI, "--content-type", "application/json", stdin=json.dumps(found))
    except subprocess.CalledProcessError as exc:
        codes = " ".join(re.findall(r"\((\w+)\)", exc.stderr))
        print(f"::error::Unexpected-drift alert failed ({' '.join(exc.cmd[1:3])} {codes}); the next run alerts again")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
