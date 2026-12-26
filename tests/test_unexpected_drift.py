"""Unexpected-drift alert of the hourly terraform/personal drift check (rec-4631)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.ci import unexpected_drift as ud

ROOT = Path(__file__).resolve().parents[1]
ALARM_TF = ROOT / "terraform" / "personal" / "unexpected_drift_alarm.tf"
SENTINEL = "sentinel-value"
POLICY = json.dumps({"Statement": [{"Action": "s3:GetObject"}]})
WIDE = json.dumps({"Statement": [{"Action": "*", "Resource": SENTINEL}]})


def _entry(address: str, before: Any, after: Any, actions: list[str] | None = None) -> dict[str, Any]:
    change = {"actions": actions or ["update"], "before": before, "after": after}
    return {"address": address, "type": address.split("[")[0].split(".")[-2], "change": change}


def _role(before: list[dict[str, str]], after: list[dict[str, str]]) -> dict[str, Any]:
    return _entry("aws_iam_role.ci", {"name": "ci", "inline_policy": before}, {"name": "ci", "inline_policy": after})


def _plan(*drift: Any, managed: str = POLICY) -> dict[str, Any]:
    values = {"name": "p", "role": "ci", "policy": managed}
    module = {"child_modules": [{"resources": [{"type": "aws_iam_role_policy", "values": values}]}]}
    return {"format_version": "1.2", "resource_drift": list(drift), "prior_state": {"values": {"root_module": module}}}


CODE = _entry("aws_lambda_function.f", {"code_sha256": "a", "layers": None}, {"code_sha256": "b", "layers": []})


@pytest.mark.parametrize(
    "entry",
    [
        CODE,
        _entry("aws_cloudwatch_metric_alarm.a", {"tags": None, "d": [{"x": ""}]}, {"tags": {}, "d": [{"x": None}]}),
        _role([], [{"name": "p", "policy": json.dumps(json.loads(POLICY), indent=1)}]),
    ],
)
def test_routine_differences_are_not_alerted(entry: dict[str, Any]) -> None:
    assert ud.unexpected_drift(_plan(entry)) == {}


@pytest.mark.parametrize(
    ("entry", "label"),
    [
        (
            _entry("aws_lambda_function.f", {"code_sha256": "a", "timeout": 1}, {"code_sha256": "b", "timeout": 2}),
            "aws_lambda_function.f: timeout",
        ),
        (_role([], [{"name": "p", "policy": POLICY}, {"name": "x", "policy": WIDE}]), "aws_iam_role.ci: inline_policy"),
        (_role([{"name": "p", "policy": POLICY}], [{"name": "p", "policy": WIDE}]), "aws_iam_role.ci: inline_policy"),
        (_entry(f'aws_ssm_parameter.s["{SENTINEL}"]', {"value": "a"}, {"value": SENTINEL}), "aws_ssm_parameter.s: value"),
        (_entry("aws_lambda_function.f", {"code_sha256": "a"}, None, ["delete"]), "aws_lambda_function.f: delete"),
        ({"address": "aws_iam_role.ci", "change": SENTINEL}, "an entry the check cannot read"),
        (SENTINEL, "an entry the check cannot read"),
    ],
)
def test_every_other_difference_is_alerted_by_name_only(entry: Any, label: str) -> None:
    found = ud.unexpected_drift(_plan(CODE, entry))
    assert list(found.values()) == [label]
    assert SENTINEL not in json.dumps(found)


@pytest.mark.parametrize("plan", [{}, {"format_version": "1.2", "resource_drift": {}}])
def test_a_document_that_is_no_plan_raises(plan: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="not a Terraform plan"):
        ud.unexpected_drift(plan)


# Like the two roles: the job's own credentials reach only S3, the drift-alert profile only the metric.
AWS_STUB = """#!/usr/bin/env bash
echo "$*" >> calls
case "$1 ${AWS_ACCESS_KEY_ID:-}${AWS_SECRET_ACCESS_KEY:-}${AWS_SESSION_TOKEN:-} $*" in
  "s3 abc "*) ;;
  "cloudwatch  "*" --profile drift-alert "*) ;;
  *) echo "An error occurred (AccessDenied)" >&2; exit 1 ;;
esac
case "$1 $2 $3" in
  "s3 cp -") cat > seen ;;
  s3*) [ -z "${READ_ERR:-}" ] || { echo "$READ_ERR" >&2; exit 1; }
       [ -f seen ] && cat seen || { echo "An error occurred (404)" >&2; exit 1; } ;;
  cloudwatch*) [ -z "${PUT_ERR:-}" ] || { echo "$PUT_ERR" >&2; exit 1; } ;;
esac
"""


def _run(tmp_path: Path, *drift: Any, **env: str) -> tuple[int, str, list[str]]:
    stub = tmp_path / "bin" / "aws"
    stub.parent.mkdir(exist_ok=True)
    stub.write_text(AWS_STUB, encoding="utf-8")
    stub.chmod(0o755)
    (tmp_path / "calls").write_text("", encoding="utf-8")
    (tmp_path / "plan.json").write_text(json.dumps(_plan(*drift)), encoding="utf-8")
    full = {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}", "PYTHONPATH": str(ROOT), **env}
    full |= {"AWS_ACCESS_KEY_ID": "a", "AWS_SECRET_ACCESS_KEY": "b", "AWS_SESSION_TOKEN": "c"}
    cmd = [sys.executable, "-m", "scripts.ci.unexpected_drift", "plan.json"]
    done = subprocess.run(cmd, cwd=tmp_path, env=full, capture_output=True, text=True, timeout=30)
    puts = [c for c in (tmp_path / "calls").read_text(encoding="utf-8").splitlines() if c.startswith("cloudwatch")]
    return done.returncode, done.stdout, puts


def test_each_difference_alerts_once_and_again_when_it_returns(tmp_path: Path) -> None:
    first = _entry("aws_ssm_parameter.s", {"value": "a"}, {"value": SENTINEL})
    second = _entry("aws_ssm_parameter.s", {"value": "a"}, {"value": f"{SENTINEL}-2"})
    code, out, puts = _run(tmp_path)
    assert (code, len(puts)) == (0, 1) and "no earlier list" in out
    code, out, puts = _run(tmp_path, first)
    assert (code, len(puts)) == (0, 1) and "::warning::New change made outside Terraform: aws_ssm_parameter.s: value" in out
    code, out, puts = _run(tmp_path, first, CODE)
    assert (code, puts) == (0, []) and "Known change" in out and "Unexpected drift: 1, new: 0, routine: 1" in out
    assert len(_run(tmp_path, second)[2]) == 1
    assert _run(tmp_path)[2] == []
    code, out, puts = _run(tmp_path, first)
    assert (code, len(puts)) == (0, 1) and SENTINEL not in out


def test_a_failed_alert_fails_the_run_and_is_retried(tmp_path: Path) -> None:
    entry = _entry("aws_ssm_parameter.s", {"value": "a"}, {"value": "b"})
    _run(tmp_path)
    code, out, _ = _run(tmp_path, entry, PUT_ERR="AccessDenied")
    assert code == 1 and "::error::" in out
    assert len(_run(tmp_path, entry)[2]) == 1
    code, _, puts = _run(tmp_path, entry, READ_ERR="An error occurred (500)")
    assert (code, puts) == (1, [])


def test_the_alarm_watches_the_metric_the_check_puts() -> None:
    values = dict(re.findall(r"^  (\w+)\s+= (.+)$", ALARM_TF.read_text(encoding="utf-8"), flags=re.M))
    assert (values["namespace"], values["metric_name"]) == (f'"{ud.NAMESPACE}"', f'"{ud.METRIC}"')
    assert (values["statistic"], values["threshold"], values["evaluation_periods"]) == ('"Sum"', "1", "1")
    assert values["comparison_operator"] == '"GreaterThanOrEqualToThreshold"'
    assert values["treat_missing_data"] == '"notBreaching"'
    assert values["alarm_actions"] == "[aws_sns_topic.alerts.arn]"
