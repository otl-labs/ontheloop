"""Check mode of terraform_bootstrap_apply_gate.preview (PLAN-bootstrap-drift-check, rec-3358).

Synthetic plans only; the sentinel proves no plan value reaches stdout.
"""

from __future__ import annotations

from typing import Any

from scripts.ci import terraform_bootstrap_apply_classify as cls
from scripts.ci import terraform_bootstrap_apply_gate as gate
from tests.fixtures.bootstrap_analyzer import BOUNDARY, pass_analyzer

SENTINEL = "SENTINEL-VALUE-NEVER-PRINTED"


def plan(*changes: dict[str, Any]) -> dict[str, Any]:
    return {
        "resource_changes": list(changes),
        "prior_state": {"values": {"root_module": {"resources": []}}},
        "configuration": {"root_module": {"resources": []}},
    }


def role_row(actions: list[str] | None = None, **after: Any) -> dict[str, Any]:
    name = "agent-platform-new"
    body = {
        "name": name,
        "permissions_boundary": BOUNDARY,
        "assume_role_policy": '{"Version":"2012-10-17","Statement":[]}',
        **after,
    }
    change = {
        "actions": actions or ["create"],
        "before": body if actions == ["update"] else None,
        "after": body,
        "after_unknown": {},
    }
    return {"address": "aws_iam_role.agent_platform_new", "mode": "managed", "type": "aws_iam_role", "change": change}


def run(p: dict[str, Any], event: str, apply_input: str | None = "", prove_input: str | None = "") -> tuple[int, str, str]:
    rows = cls.build_rows(cls.Plan(p))
    return gate.preview(p, pass_analyzer(rows), event, apply_input, prove_input)


class TestCheckMode:
    def test_schedule_with_no_rows_converges(self) -> None:
        rc, out, gh = run(plan(), "schedule")
        assert rc == 0 and "BOOTSTRAP_CHECK converged" in out
        assert "has_changes=false" in gh and "verdict=NO_CHANGES" in gh

    def test_schedule_with_a_created_row_fails_as_unapplied(self) -> None:
        rc, out, gh = run(plan(role_row()), "schedule")
        assert rc == 1 and "BOOTSTRAP_NOT_CONVERGED rows=1 out_of_band=0 unapplied=1" in out
        assert "- aws_iam_role.agent_platform_new unapplied" in out
        assert "has_changes=false" in gh and "verdict=NOT_CONVERGED" in gh

    def test_updated_row_in_resource_drift_is_out_of_band(self) -> None:
        p = plan(role_row(actions=["update"]))
        p["resource_drift"] = [{"address": "aws_iam_role.agent_platform_new", "change": {"actions": ["update"]}}]
        rc, out, _ = run(p, "schedule")
        assert rc == 1 and "aws_iam_role.agent_platform_new out_of_band" in out and "out_of_band=1 unapplied=0" in out

    def test_drift_only_plan_does_not_fail(self) -> None:
        p = plan()
        p["resource_drift"] = [{"address": "aws_iam_role.x", "change": {"actions": ["update"]}}]
        rc, out, _ = run(p, "schedule")
        assert rc == 0 and "BOOTSTRAP_CHECK converged" in out

    def test_dispatch_with_both_flags_empty_is_a_check(self) -> None:
        assert run(plan(role_row()), "workflow_dispatch", "false", "false")[0] == 1
        assert "BOOTSTRAP_CHECK converged" in run(plan(), "workflow_dispatch", "", "")[1]

    def test_call_without_the_flags_keeps_todays_preview(self) -> None:
        rc, out, gh = gate.preview(plan(role_row()), pass_analyzer(cls.build_rows(cls.Plan(plan(role_row())))), "schedule")
        assert rc == 0 and "BOOTSTRAP_APPLY_PREVIEW verdict=REVIEWABLE" in out and "has_changes=true" in gh

    def test_apply_or_prove_ticked_keeps_todays_preview(self) -> None:
        for a, b in (("true", "false"), ("false", "true")):
            rc, out, gh = run(plan(role_row()), "workflow_dispatch", a, b)
            assert rc == 0 and "BOOTSTRAP_APPLY_PREVIEW verdict=REVIEWABLE" in out and "has_changes=true" in gh

    def test_push_is_unchanged(self) -> None:
        rc, out, gh = run(plan(role_row()), "push")
        assert rc == 0 and "BOOTSTRAP_APPLY_PREVIEW" in out and "has_changes=true" in gh

    def test_analyzer_refused_still_exits_one_in_check_mode(self) -> None:
        p = plan()
        analyzer = pass_analyzer([])
        analyzer["verdict"] = "REFUSED"
        rc, out, _ = gate.preview(p, analyzer, "schedule", "", "")
        assert rc == 1 and "ANALYZER_REFUSED" in out and "BOOTSTRAP_CHECK converged" not in out

    def test_no_plan_value_is_printed(self) -> None:
        p = plan(role_row(tags={"k": SENTINEL}))
        _, out, gh = run(p, "schedule")
        assert SENTINEL not in out and SENTINEL not in gh


def test_protected_row_in_check_mode_is_a_failed_check_not_a_cloudshell_ask() -> None:
    p = plan(role_row(name="PlatformAdmin"))
    rc, out, gh = run(p, "schedule")
    assert rc == 1 and "BOOTSTRAP_NOT_CONVERGED rows=1" in out and "verdict=NOT_CONVERGED" in gh
    assert "CLOUDSHELL_REQUIRED" not in out and "CLOUDSHELL_REQUIRED" not in gh
