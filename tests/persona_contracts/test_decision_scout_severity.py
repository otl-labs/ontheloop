"""rec-8107 acceptance: the decision scout's severity turns on what the plan says, never on how small the fix is."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs/contracts/personas/decision_scout.yaml"
SKILL = ROOT / ".claude/skills/decision-scout/SKILL.md"

BLOCK = "built as written, it does what the clause forbids or sets aside what it requires; the plan must pivot."
WARN = (
    "the plan itself records that breach (an amendment of the clause, or the open recommendation that owns that gap), is"
    " silent on a requirement, or breaks the clause only if built one way."
)
NOTE = "edges close to the decision's domain without violating it."


def _step_5(text: str, start: str, end: str) -> str:
    """One lane's step 5, with the two lanes' list and sentence punctuation made the same."""
    step = text[text.index(start) : text.index(end)]
    step = re.sub(r"- \*\*(BLOCK|WARN|NOTE)\*\* -- ", r"\1: ", step)
    return " ".join(step.split())


def _lanes() -> dict[str, str]:
    template = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["prompt_template"]
    return {
        "persona": _step_5(template, "[step 5]", "[step 6]"),
        "skill": _step_5(SKILL.read_text(encoding="utf-8"), "\n5. ", "\n6. "),
    }


def test_a_broken_clause_is_a_block_however_small_the_fix() -> None:
    for lane, step in _lanes().items():
        assert "by what the plan says, never by how small the fix is" in step, lane
        assert f"BLOCK: {BLOCK}" in step, lane
        assert "refactor" not in step, lane


def test_warn_is_for_a_recorded_or_unsettled_breach_and_both_lanes_agree() -> None:
    for lane, step in _lanes().items():
        assert step.endswith(f"WARN: {WARN} NOTE: {NOTE}"), lane


def test_the_managed_service_flag_stays_a_warn() -> None:
    for lane in (CONTRACT, SKILL):
        text = " ".join(lane.read_text(encoding="utf-8").split())
        assert re.search(r"[Ff]lag CONTRADICT WARN, whatever step 5 says, when", text), lane.name
