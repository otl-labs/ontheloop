"""PLAN-serves-claim-verification (rec-4915): step 12p serves verdict pins and decision-entry.yaml contract pins."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
_CRITIC = REPO / "docs/contracts/personas/plan_critic.yaml"
_ENTRY = REPO / "docs/contracts/decision-entry.yaml"


def _flat(text: str) -> str:
    return " ".join(text.split())


class TestCritiquePins:
    def test_12p_adjudicates_each_serves_id(self) -> None:
        template = _flat(yaml.safe_load(_CRITIC.read_text(encoding="utf-8"))["prompt_template"])
        text = template[template.index("[step 12p]") : template.index("Phase 2b")]
        for phrase in (
            "when the plan drafts a numbered decision (in scope or in approved_text)",
            "quote the body sentence that satisfies or fails",
            "the clause deciding its kind under the kind test there",
            "the sentence serves.verification requires for each serves id",
            "any mismatch is blocking",
            "Otherwise mark the check na",
        ):
            assert phrase in text, phrase


class TestContractPins:
    def test_serves_semantics_and_verification(self) -> None:
        serves = yaml.safe_load(_ENTRY.read_text(encoding="utf-8"))["metadata_envelope"]["field_shapes"]["serves"]
        semantics = _flat(serves["semantics"])
        assert "plan-critique step 12p verifies the claim" in semantics
        assert "the decision scout verifies the claim" not in semantics
        verification = _flat(serves["verification"])
        for phrase in (
            "own_clauses",
            "an Intent or Problem sentence alone never counts",
            "corroborates and never substitutes",
            "is a witness, never the evidence",
            "never add text to fit the claim",
        ):
            assert phrase in verification, phrase
