"""Pins on the code_reviewer dual-run surfaces that are agent instructions (rec-5904: the /implement run hold)."""

from __future__ import annotations

from pathlib import Path

from scripts.personas.dual_run import count

ROOT = Path(__file__).resolve().parents[2]
IMPLEMENT_MD = (ROOT / ".claude/commands/implement.md").read_text(encoding="utf-8")


def test_implement_holds_the_merge_until_the_heads_advisory_run_completes() -> None:
    body = IMPLEMENT_MD.split(count.HEADING, 1)[1].split("\n## ", 1)[0]
    assert "pushes and merges as Step 7 already says" not in body
    for phrase in (
        "Run hold",
        "every push of a PR head",
        "ci.yml/runs",
        "persona-verdict.yml/runs",
        "--paginate",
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
