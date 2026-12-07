"""Wiring of convergence-health.yml, the liveness heartbeat and its CloudWatch dead-man (rec-6000)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "convergence-health.yml"
HEARTBEAT_TF = ROOT / "terraform" / "personal" / "convergence_health_heartbeat.tf"
ROLES_TF = ROOT / "terraform" / "personal" / "oidc_ci_roles.tf"


class TestWorkflowWiring:
    def _workflow_text(self) -> str:
        path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "convergence-health.yml"
        return path.read_text(encoding="utf-8")

    def test_step_invokes_sensor_liveness_with_gh_token(self) -> None:
        text = self._workflow_text()
        assert "Assert scheduled loop liveness (LSA-02)" in text
        assert "--sensor-liveness" in text

    def test_header_states_alarm_only_invariants(self) -> None:
        text = self._workflow_text()
        assert "LSA-02" in text
        assert "no schedule edit" in text
        assert "no workflow_dispatch of a stale peer" in text


def _steps() -> list[dict[str, Any]]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["health-check"]["steps"]


def _heartbeat_step() -> dict[str, Any]:
    steps = _steps()
    idx = next(i for i, st in enumerate(steps) if st.get("id") == "liveness")
    return steps[idx + 1]


def _metric() -> tuple[str, str]:
    run = str(_heartbeat_step()["run"])
    return (
        re.search(r"--namespace (\S+)", run).group(1),  # type: ignore[union-attr]
        re.search(r"--metric-name (\S+)", run).group(1),  # type: ignore[union-attr]
    )


class TestLivenessHeartbeat:
    def test_heartbeat_step_follows_the_sweep_on_success_only(self) -> None:
        step = _heartbeat_step()
        cond = str(step["if"])
        assert "!cancelled()" in cond and "steps.liveness.outcome == 'success'" in cond and "refs/heads/main" in cond
        assert "put-metric-data" in step["run"]
        assert _metric() == ("AgentPlatform/ConvergenceHealth", "LivenessSweepSucceeded")

    def test_dead_man_alarm_watches_the_heartbeat(self) -> None:
        text = HEARTBEAT_TF.read_text(encoding="utf-8")
        namespace, metric = _metric()
        for expected in (
            f'namespace           = "{namespace}"',
            f'metric_name         = "{metric}"',
            'statistic           = "SampleCount"',
            "period              = 3600",
            "evaluation_periods  = 2",
            "threshold           = 1",
            'comparison_operator = "LessThanThreshold"',
            'treat_missing_data  = "breaching"',
            "alarm_actions   = [aws_sns_topic.alerts.arn]",
            "ok_actions      = [aws_sns_topic.alerts.arn]",
            "actions_enabled = local.workflow_dispatch_production",
        ):
            assert expected in text, expected

    def test_branch_role_may_put_only_the_heartbeat_namespace(self) -> None:
        text = ROLES_TF.read_text(encoding="utf-8")
        doc = text[
            text.index('data "aws_iam_policy_document" "github_ci_branch"') : text.index(
                'resource "aws_iam_role_policy" "github_ci_branch"'
            )
        ]
        statements = re.findall(r"\n  statement \{.*?\n  \}\n", doc, flags=re.S)
        puts = [st for st in statements if "cloudwatch:PutMetricData" in st]
        assert len(puts) == 1
        namespace, _ = _metric()
        assert 'test     = "StringEquals"' in puts[0]
        assert 'variable = "cloudwatch:namespace"' in puts[0]
        assert f'values   = ["{namespace}"]' in puts[0]
