"""/plan opens the draft plan PR before the first decision scout round (rec-6351)."""

from pathlib import Path

_PLAN_CMD = Path(".claude/commands/plan.md")


def _step6() -> str:
    text = _PLAN_CMD.read_text(encoding="utf-8")
    return text[text.index("## Step 6") : text.index("## Step 7")]


def test_draft_plan_pr_opens_before_the_first_decision_scout_round() -> None:
    step6 = _step6()
    branch_check = step6.index("run Step 7's branch check")
    first_write = step6.index("docs/plans/PLAN-{slug}.yaml")
    pr_open = step6.index("open the draft plan PR")
    dispatch = step6.index("Dispatch and handle verdicts")
    assert branch_check < first_write < pr_open < dispatch
    assert "on a clean pushed head" in step6[dispatch:]
    assert "name the tracked plan" in step6[dispatch:]
    assert "never a copy" in step6 and "`PERSONA_RESULT`" in step6
    assert "scratch" not in step6 and "/tmp/" not in step6
