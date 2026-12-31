"""rec-6285 acceptance: the plan_critic checks a plan against itself before tracing it against main."""

from __future__ import annotations

from pathlib import Path
from typing import get_args

import yaml

from scripts.roadmap.plan_document import PlanDocument, WeakeningDisposition

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs/contracts/personas/plan_critic.yaml"
SKILL = ROOT / ".claude/skills/plan-critique/SKILL.md"


def _norm(text: str) -> str:
    return " ".join(text.split())


def _contract() -> dict:
    return yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))


def _step_5d() -> str:
    template = _norm(_contract()["prompt_template"])
    start = template.index("[step 5d]")
    return template[start : template.index("Phase 2", start)]


def test_prompt_requires_a_self_consistency_pass() -> None:
    contract = _contract()
    span = _step_5d()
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


def test_weakening_sentence_scoped_to_planned_change() -> None:
    span = _step_5d()
    assert "planned-change" in get_args(WeakeningDisposition.model_fields["disposition"].annotation)
    assert "planned-change" in span
    sentence = next(part for part in span.split(". ") if "weakening_dispositions" in part)
    assert "planned-change" in sentence
    assert "from the plan text alone" in span
    assert "before any read of main" not in span


def test_prompt_does_not_require_handoff_policy() -> None:
    """rec-7800: no push needs a local full run, so neither critic lane asks a plan to promise one."""
    contract = _contract()
    assert contract["contract_version"] >= 9
    lanes = {"prompt": contract["prompt_template"], "skill": SKILL.read_text(encoding="utf-8").replace("`", "")}
    for lane, raw in lanes.items():
        text = _norm(raw)
        assert "blocking handoff policy" not in text, lane
        assert "CI-only handoff" not in text, lane
        assert "a plan without a handoff_policy or a full-tier step is no finding" in text, lane
        assert "invents a third validation tier, treats mapped coverage or readiness as authoritative" in text, lane
        assert "counts a red, unfinished or unread full run on main as a pass" in text, lane
