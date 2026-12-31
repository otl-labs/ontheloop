"""The approver's plan summary holds names only and is refused when a value slips through."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


ACCOUNT = "9" * 12
PRIVATE = "a_private_value"


def _show(tmp_path: Path, address: str) -> str:
    """The real script, digest, tfvars wrapper and redaction check; only the aws call is stubbed."""
    aws = tmp_path / "bin/aws"
    aws.parent.mkdir()
    tfvars = f'account_id = "{ACCOUNT}"\nplatform_dev_external_id = "{PRIVATE}"'
    aws.write_text(f"#!/bin/bash\ncat <<'EOF'\n{tfvars}\nEOF\n", encoding="utf-8")
    aws.chmod(0o755)
    change = {"actions": ["update"], "before": {"name": "old-value"}, "after": {"name": "new-value"}}
    plan = {"resource_changes": [{"address": address, "type": "aws_s3_bucket", "name": "x", "change": change}]}
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    env = {**os.environ, "PATH": f"{aws.parent}{os.pathsep}{os.environ['PATH']}"}
    command = ["bash", str(ROOT / "scripts/ci/show_plan_names.sh"), str(tmp_path)]
    done = subprocess.run(command, capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_summary_names_the_change_and_no_value(tmp_path: Path) -> None:
    shown = _show(tmp_path, "aws_s3_bucket.x")
    assert "aws_s3_bucket.x" in shown
    assert "new-value" not in shown


def test_a_plan_that_names_a_private_value_is_not_shown(tmp_path: Path) -> None:
    shown = _show(tmp_path, f"aws_s3_bucket.{PRIVATE}")
    assert PRIVATE not in shown
    assert "could not be shown safely" in shown


def _steps(name: str, job: str) -> dict[str, dict]:
    doc = yaml.safe_load((ROOT / f".github/workflows/{name}.yml").read_text(encoding="utf-8"))
    return {step["id"]: step for step in doc["jobs"][job]["steps"] if "id" in step}


def test_both_heal_workflows_show_the_fresh_plan_before_they_store_it() -> None:
    for name, job in (("terraform-apply-sandbox", "apply-sandbox"), ("reconcile", "apply-reconcile")):
        ids = list(_steps(name, job))
        assert ids.index("show_plan") < ids.index("store_fresh_plan"), name


def test_every_plan_the_first_job_leaves_unapplied_is_shown() -> None:
    """A pushed plan the guard blocks or the reviewer answers REVISE skips the apply step, as a fresh plan does."""
    steps = _steps("terraform-apply-sandbox", "apply-sandbox")
    assert steps["show_plan"]["if"] == "success() && steps.apply.outcome == 'skipped'"
    assert list(steps).index("apply") < list(steps).index("show_plan")
    assert steps["fetch_plan"]["with"]["produce-plan-json"] == "true"
