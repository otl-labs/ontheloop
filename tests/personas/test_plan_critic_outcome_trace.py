"""rec-6074 acceptance: plan_critic [step 5d] predicted-outcome trace, one text for both critic lanes."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs/contracts/personas/plan_critic.yaml"
SKILL = ROOT / ".claude/skills/plan-critique/SKILL.md"


def _norm(text: str) -> str:
    return " ".join(text.split())


def test_definition_has_predicted_outcome_trace_step() -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    template = _norm(contract["prompt_template"])
    start = template.index("[step 5d]")
    span = template[start : template.index("Phase 2", start)]
    for claim in (
        "Predicted-outcome trace",
        "walk the plan's own case through them",
        "quotes the plan's sentence and cites the contradicting file and line",
        "it meets (a) or (b), name which, and is blocking",
        "could not trace is a nit",
        "answer every line of the plan_obligations report",
    ):
        assert claim in span, claim
    assert "5d" in contract["output_schema"]["properties"]["checks"]["items"]["properties"]["check"]["enum"]
    assert contract["contract_version"] >= 5
    assert "every step 5d prediction is traced or reported untraced" in template
    skill = _norm(SKILL.read_text(encoding="utf-8"))
    assert "git show origin/main:docs/contracts/personas/plan_critic.yaml" in skill
    assert "walk the plan's own case" not in skill
    assert "one line per id of the checks enum" in skill
