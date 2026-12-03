"""Pins on the code_reviewer dual-run surfaces that are agent instructions (rec-5904: the /implement run hold)."""

from __future__ import annotations

import re
from pathlib import Path

from scripts.personas.dual_run import count, pairing, registration
from scripts.personas.dual_run.judge import HeadFacts, PrFacts, Review
from src.persona_hosts.image_pin import PIN_PATH

ROOT = Path(__file__).resolve().parents[2]
IMPLEMENT_MD = (ROOT / ".claude/commands/implement.md").read_text(encoding="utf-8")
IMPLEMENT_SKILL = (ROOT / ".claude/skills/implement/SKILL.md").read_text(encoding="utf-8")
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


def test_implement_holds_the_merge_until_the_heads_advisory_run_completes() -> None:
    body = IMPLEMENT_MD.split(count.HEADING, 1)[1].split("\n## ", 1)[0]
    assert "pushes and merges as Step 7 already says" not in body
    for phrase in (
        "Run hold",
        "every push of a PR head",
        "ci.yml/runs",
        "persona-verdict.yml/runs",
        "| .status'",
        "@{u}",
        ".created_at >=",
        "completed",
        "20 minutes",
        "self-wake",
        "Never sleep or poll",
        "the merge call",
        "auto-merge",
        "update-branch",
        "its body is never read",
        "reads null",
        "go ahead after the first check",
    ):
        assert phrase in body, phrase
    step7 = IMPLEMENT_MD.split("## Step 7", 1)[1].split("\n" + count.HEADING, 1)[0]
    paragraph = next(p for p in step7.split("\n\n") if "recurring scheduled re-check" in p)
    assert "run hold" in paragraph.lower()
    assert "gh api" in step7 and "overrides the implement skill" in step7
    assert "not available on the web harness" not in step7


def _gh_spans(text: str) -> list[str]:
    return [s for s in re.findall(r"`([^`]*)`", text) if "actions/workflows/" in s]


def test_run_hold_reads_unfiltered_run_listings() -> None:
    body = IMPLEMENT_MD.split(count.HEADING, 1)[1].split("\n## ", 1)[0]
    spans = _gh_spans(body)
    assert len(spans) == 2
    ci = next(s for s in spans if "ci.yml/runs" in s)
    verdict = next(s for s in spans if "persona-verdict.yml/runs" in s)
    for span in spans:
        assert re.findall(r"-f \S+", span) == ["-f per_page=100"], span
        assert "--paginate" not in span
    for clause in ('.head_sha == "<head>"', '.event == "pull_request"', '.status == "completed"'):
        assert clause in ci, clause
    for clause in ('.display_title == "persona-verdict pull_request <head>"', '.created_at >= "<CI time>"'):
        assert clause in verdict, clause
    assert "rec-5909" in body


def test_a_persona_image_pin_pr_reads_no_in_session_lane() -> None:
    ctx = pairing.Context(ROW, ("agent/", "claude/", "ccr-"), lambda _t: "enabled")
    pin = pairing.pair_pr(_pin_pr((PIN_PATH,)), ctx)
    assert [h.skip_reason for h in pin] == ["no_in_session_lane"] * 2
    mixed = pairing.pair_pr(_pin_pr((PIN_PATH, "docs/plans/PLAN-x.yaml")), ctx)
    assert [h.skip_reason for h in mixed] == ["no_pair"] * 2
    assert PIN_PATH in ROW.skip_reason_meaning["no_in_session_lane"]


def test_the_commit_flow_runs_the_head_review_after_every_push() -> None:
    flow = IMPLEMENT_SKILL.split("### IMPLEMENTATION Commit Flow", 1)[1].split("\n### ", 1)[0]
    assert count.HEADING in flow
    assert "every later push" in flow
    assert "subject_sha" in flow and "dispatch the review again" in flow


def test_the_review_result_line_reads_the_head_itself() -> None:
    out = CODE_REVIEW_SKILL.split("## Output Format", 1)[1]
    assert "git rev-parse HEAD" in out and "git status --porcelain --untracked-files=no" in out
    assert "neither is ever null" in out
    assert '"subject_sha": "[git rev-parse HEAD]"' not in out
