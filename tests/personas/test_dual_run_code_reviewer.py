"""Pins on code_reviewer's pairing of image pin PRs and on the code-review skill's result line."""

from __future__ import annotations

from pathlib import Path

from scripts.personas.dual_run import pairing, registration
from scripts.personas.dual_run.judge import HeadFacts, PrFacts, Review
from src.persona_hosts.image_pin import PIN_PATH

ROOT = Path(__file__).resolve().parents[2]
CODE_REVIEW_SKILL = (ROOT / ".claude/skills/code-review/SKILL.md").read_text(encoding="utf-8")
ROW = registration.parse_row((ROOT / registration.PATH).read_text(encoding="utf-8"), "code_reviewer")


def _pin_pr(paths: tuple[str, ...]) -> PrFacts:
    actions = Review(
        run_ref="litellm:gha:1/1/r",
        verdict="PROCEED",
        findings=(),
        definition_sha256="d" * 64,
        served_model="m",
        dirty=False,
        parsed=True,
    )
    heads = [
        HeadFacts(sha=f"h{i}", committed_at=100.0 + i, in_session=[], actions=[actions], actions_created_at=101.0 + i)
        for i in range(2)
    ]
    return PrFacts(
        number=2618, heads=heads, branch="claude/x", state="closed", merged_at=300.0, closed_at=300.0, changed_paths=paths
    )


def test_a_persona_image_pin_pr_reads_no_in_session_lane() -> None:
    ctx = pairing.Context(ROW, ("agent/", "claude/", "ccr-"), lambda _t: "enabled")
    pin = pairing.pair_pr(_pin_pr((PIN_PATH,)), ctx)
    assert [h.skip_reason for h in pin] == ["no_in_session_lane"] * 2
    mixed = pairing.pair_pr(_pin_pr((PIN_PATH, "docs/plans/PLAN-x.yaml")), ctx)
    assert [h.skip_reason for h in mixed] == ["no_pair"] * 2
    assert PIN_PATH in ROW.skip_reason_meaning["no_in_session_lane"]


def test_the_review_result_line_reads_the_head_itself() -> None:
    out = CODE_REVIEW_SKILL.split("## Output Format", 1)[1]
    assert "git rev-parse HEAD" in out and "git status --porcelain --untracked-files=no" in out
    assert "neither is ever null" in out
    assert '"subject_sha": "[git rev-parse HEAD]"' not in out
