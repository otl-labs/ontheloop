"""The routine in-session reviewers are gone; each stays only as its outage fallback (T4.28 c7, rec-8046)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DUAL_RUN = "docs/contracts/persona-dual-run.yaml"
SWITCH = "gates.code_reviewer.verdict_source"


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_implement_keeps_the_in_session_code_review_only_as_the_outage_fallback() -> None:
    command, skill = _text(".claude/commands/implement.md"), _text(".claude/skills/implement/SKILL.md")
    for text in (command, skill):
        assert not re.search(r"dual[- ]run|run hold|head review|T4\.28 c5", text, re.I)
    step5 = _flat(command.split("## Step 5: Code Review", 1)[1].split("\n## Step 6", 1)[0])
    assert "On `actions`, dispatch no review here" in step5
    assert "On `in_session`, the rest of this step applies" in step5
    before, rest = skill.split("\n## Code Review Protocol (outage fallback for Workflow Step 5)\n", 1)
    fallback, after = rest.split("\n## ", 1)
    opening = _flat(fallback.split("### Trigger", 1)[0])
    assert opening.startswith(f"Applies only while `{SWITCH}` reads `in_session` on origin/main")
    assert "Decision 264 cl.5" in opening and "On `actions`, dispatch no review" in opening
    assert "Invoke the `code-review` skill" in fallback
    assert "Invoke the `code-review` skill" not in before + after


def test_the_ended_code_review_audit_and_its_tools_are_gone() -> None:
    doc = yaml.safe_load(_text(DUAL_RUN))
    assert "code_reviewer" not in doc["samples"]
    row = doc["personas"]["code_reviewer"]
    assert row["status"] == "closed" and row["n"] is None
    assert doc["contract"]["evaluator"]["agent_surface"] == ".claude/commands/plan.md"
    assert not (ROOT / "scripts/personas/disposition").exists()
    assert not (ROOT / "scripts/personas/dual_run_seed_variants.py").exists()


def test_t4_28_c7_reads_met_by_this_plan() -> None:
    items = yaml.safe_load(_text("docs/ROADMAP-PLATFORM.yaml"))["tier_items"]
    item = next(i for i in items if i["id"] == "T4.28")
    c7 = next(c for c in item["exit_criteria"] if c["id"] == "c7")
    assert (c7["status"], c7["met_by"]) == ("met", "code-reviewer-remove")
