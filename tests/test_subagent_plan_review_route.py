"""review.sh's opt-in REVISE route (rec-5205, Decision 265): REVISE_ROUTES exactly "true" exits 0 with outcome=revise."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.fixtures.review_sh_harness import ReviewShHarness, envelope

ROOT = Path(__file__).parent.parent
ACTION_YML = ROOT / ".github" / "actions" / "subagent-plan-review" / "action.yml"

_RECORDED_REVISE_REASON = (
    "`aws_iam_role_policy.github_ci_trusted_plan` is losing the `TfstateGithubRead` SID - this removes "
    "Terraform-state read access from the CI plan role."
)
_ROUTED_LINE = "Routed to the tf-gated-apply Environment: approve only after reading the reason above (rec-5205)."


@pytest.fixture()
def harness(tmp_path: Path) -> ReviewShHarness:
    return ReviewShHarness(tmp_path)


def test_revise_routes_with_opt_in(harness: ReviewShHarness) -> None:
    harness.run(envelope("REVISE too broad"), revise_routes="true")
    assert harness.rc == 0
    assert harness.outcome == "revise"
    assert harness.claude_calls == 1
    assert not harness.retry_transcript.exists()
    assert "## Subagent review REVISE\n\n> too broad\n" in harness.summary
    assert _ROUTED_LINE in harness.summary
    assert "::warning::[SUBAGENT-REVIEW] REVISE routed to tf-gated-apply (rec-5205)" in harness.stderr
    assert "Subagent returned REVISE; routing to tf-gated-apply for operator approval." in harness.stderr


@pytest.mark.parametrize("value", [None, "", "false", "TRUE", "yes"])
def test_revise_fails_closed_without_opt_in(harness: ReviewShHarness, value: str | None) -> None:
    harness.run(envelope("REVISE too broad"), revise_routes=value)
    assert harness.rc == 1
    assert harness.outcome == "revise"
    assert "Subagent returned REVISE; failing closed." in harness.stderr
    assert _ROUTED_LINE not in harness.summary
    assert "::warning::" not in harness.stderr


def test_starved_still_blocks_with_opt_in(harness: ReviewShHarness) -> None:
    starved = envelope("", subtype="error_max_turns", is_error=True)
    harness.run(starved, starved, revise_routes="true")
    assert harness.rc == 1
    assert harness.outcome == "starved"
    assert harness.claude_calls == 2
    assert harness.retry_transcript.exists()


def test_proceed_unchanged_with_opt_in(harness: ReviewShHarness) -> None:
    harness.run(envelope("PROCEED"), revise_routes="true")
    assert harness.rc == 0
    assert harness.outcome == "proceed"
    assert _ROUTED_LINE not in harness.summary


def test_action_maps_revise_routes_env() -> None:
    action = yaml.safe_load(ACTION_YML.read_text(encoding="utf-8"))
    assert action["runs"]["steps"][0]["env"]["REVISE_ROUTES"] == "${{ inputs.revise-routes }}"
    assert action["inputs"]["revise-routes"]["default"] == "false"
    assert action["inputs"]["revise-routes"]["required"] is False


def test_rec_5205_sid_removal_routes(harness: ReviewShHarness) -> None:
    harness.run(envelope("REVISE " + _RECORDED_REVISE_REASON), revise_routes="true")
    assert harness.rc == 0
    assert harness.outcome == "revise"
    assert f"> {_RECORDED_REVISE_REASON}\n" in harness.summary
    assert _ROUTED_LINE in harness.summary


# The reviewer's reply in push run 51124023197, which was cut at 500 characters.
_LONG_REPLY = """\
REVISE: The new resources schedule automatic runs of a `terraform_bootstrap_apply` workflow, and that should get human review rather than auto-apply.

- **The shape itself looks benign.** It adds one EventBridge schedule rule, its target, a "not fired" alarm, and an `events.amazonaws.com` → `lambda:InvokeFunction` permission on `agent-platform-workflow-dispatcher`. This matches the 30 existing dispatch rule, target and permission sets, and changes no IAM, trust or destroy.
- **The concern is what gets scheduled.** A bootstrap Terraform layer usually manages the CI roles, the OIDC provider (`aws_iam_openid_connect_provider`), trust policies and permission boundaries. These are exactly what the deterministic guard keeps out of the auto-apply path.
- **Two values can't be checked from the digest.** The target's `input` and `input_transformer` are not shown. So I can't confirm which workflow, ref or arguments the dispatcher will receive, or whether that workflow has its own approval gate.
- **This could become a side door around the guard.** Unattended, recurring applies of the bootstrap stack would happen outside this pipeline's guard and review. The guard here only checks this plan's own resources, not what the scheduled job later applies.

Before applying, a human should confirm three things:
1. The bootstrap-apply workflow is plan-only, or has a required environment or manual approval gate.
2. The dispatched workflow, ref and inputs are pinned.
3. Scheduling a bootstrap apply is intended for sandbox."""  # noqa: E501


def test_full_revise_reason_reaches_the_run_page_and_log(harness: ReviewShHarness) -> None:
    harness.run(envelope(_LONG_REPLY), revise_routes="true")
    assert harness.outcome == "revise"
    reason = _LONG_REPLY.removeprefix("REVISE: ")
    quoted = "\n".join(f"> {line}".rstrip() for line in reason.split("\n"))
    assert f"## Subagent review REVISE\n\n{quoted}\n" in harness.summary
    log_line = next(line for line in harness.stderr.splitlines() if "REVISE reason:" in line)
    assert log_line.strip() == "[SUBAGENT-REVIEW] REVISE reason: " + " ".join(reason.split())
