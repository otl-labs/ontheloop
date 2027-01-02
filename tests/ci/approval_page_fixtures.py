"""Shared inputs of the approval page tests: a plan with every kind of change, and the real page script with aws stubbed."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ACCOUNT = "9" * 12
PRIVATE = "a_private_value"


def change(address: str, rtype: str, actions: list[str]) -> dict[str, Any]:
    body = {"actions": actions, "before": {"name": "old-value"}, "after": {"name": "new-value"}}
    return {"address": address, "type": rtype, "name": address.rsplit(".", 1)[-1], "change": body}


MIXED = [
    change("aws_lambda_function.worker", "aws_lambda_function", ["update"]),
    change("aws_cloudwatch_event_rule.hourly", "aws_cloudwatch_event_rule", ["update"]),
    change("aws_sns_topic_policy.alerts", "aws_sns_topic_policy", ["update"]),
    change("aws_s3_bucket_public_access_block.lake", "aws_s3_bucket_public_access_block", ["update"]),
    change("aws_s3_bucket_versioning.lake", "aws_s3_bucket_versioning", ["update"]),
    change("aws_s3_bucket_lifecycle_configuration.lake", "aws_s3_bucket_lifecycle_configuration", ["update"]),
    change('aws_iam_role.runner["secret-key"]', "aws_iam_role", ["update"]),
    change("aws_dynamodb_table.counters", "aws_dynamodb_table", ["delete", "create"]),
    change("aws_made_up_thing.new", "aws_made_up_thing", ["create"]),
    change("aws_s3_bucket.unchanged", "aws_s3_bucket", ["no-op"]),
]


def stub_env(tmp_path: Path) -> dict[str, str]:
    aws = tmp_path / "bin/aws"
    aws.parent.mkdir(exist_ok=True)
    tfvars = f'account_id = "{ACCOUNT}"\nplatform_dev_external_id = "{PRIVATE}"'
    log = tmp_path / "aws.log"
    aws.write_text(f"#!/bin/bash\necho \"$*\" >> '{log}'\ncat <<'EOF'\n{tfvars}\nEOF\n", encoding="utf-8")
    aws.chmod(0o755)
    return {**os.environ, "PATH": f"{aws.parent}{os.pathsep}{os.environ['PATH']}"}


def write_plan(tmp_path: Path, changes: list[dict[str, Any]]) -> Path:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"resource_changes": changes}), encoding="utf-8")
    return path


def show(tmp_path: Path, changes: list[dict[str, Any]], verdict: str = "PASS") -> subprocess.CompletedProcess[str]:
    """The real page script, list, digest, tfvars wrapper and redaction check; only the aws call is stubbed."""
    plan = write_plan(tmp_path, changes)
    command = ["bash", str(ROOT / "scripts/ci/show_plan_names.sh"), str(tmp_path), str(plan), verdict]
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, env=stub_env(tmp_path), check=False)
