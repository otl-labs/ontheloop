"""rec-6285 acceptance: the plan_critic checks a plan against itself before tracing it against main."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.roadmap.plan_document import PlanDocument

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs/contracts/personas/plan_critic.yaml"
SKILL = ROOT / ".claude/skills/plan-critique/SKILL.md"


def _norm(text: str) -> str:
    return " ".join(text.split())


def test_prompt_requires_a_self_consistency_pass() -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    template = _norm(contract["prompt_template"])
    start = template.index("[step 5d]")
    span = template[start : template.index("Phase 2", start)]
    for field in ("constraints", "acceptance_criteria", "item_outcomes", "weakening_dispositions"):
        assert field in PlanDocument.model_fields, field
        assert field in span, field
    assert "check the plan against itself" in span
    assert "promises compared" in span
    for case_token in ("field_semantics", "staging_disabled"):
        assert case_token not in span, case_token
    assert contract["contract_version"] >= 8
    item = next(line for line in SKILL.read_text(encoding="utf-8").splitlines() if line.startswith("5d."))
    for pointer in ("[step 5d]", "docs/contracts/personas/plan_critic.yaml", "origin/main"):
        assert pointer in item, pointer
