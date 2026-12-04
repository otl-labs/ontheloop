"""Mirror test for scripts/roadmap/plan_item_outcomes.py and its PlanDocument wiring (rec-5990)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from scripts.roadmap import plan_item_outcomes as model
from scripts.roadmap.plan_document import PlanDocument
from scripts.roadmap.plan_item_outcomes import ItemOutcomes

_CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "item-outcomes.yaml"
_BOUND = {"kind": "count", "limit": "0 deferred at window close", "failing_step": 1}


def _pipeline(**over: object) -> dict:
    base = {
        "pipeline": True,
        "outcomes": [{"outcome": "sent", "ends": "delivered"}],
        "denominator": "proxy-logged model calls per UTC day",
        "reconcile_step": 2,
    }
    base.update(over)
    return base


def test_not_pipeline_reason_rules() -> None:
    ItemOutcomes.model_validate({"pipeline": False, "not_pipeline_reason": "x" * 20})
    for bad in ({"pipeline": False, "not_pipeline_reason": "x" * 19}, {"pipeline": False}):
        with pytest.raises(ValidationError):
            ItemOutcomes.model_validate(bad)
    with pytest.raises(ValidationError):
        ItemOutcomes.model_validate(_pipeline(not_pipeline_reason="x" * 30))
    with pytest.raises(ValidationError):
        ItemOutcomes.model_validate({"pipeline": False, "not_pipeline_reason": "x" * 20, "outcomes": _pipeline()["outcomes"]})
    with pytest.raises(ValidationError):
        ItemOutcomes.model_validate({"pipeline": False, "not_pipeline_reason": "x" * 20, "denominator": "d"})


def test_named_loss_needs_bound_or_acceptance() -> None:
    def build(row: dict) -> ItemOutcomes:
        return ItemOutcomes.model_validate(_pipeline(outcomes=[row]))

    build({"outcome": "deferred", "ends": "named_loss", "bound": _BOUND})
    build({"outcome": "expired", "ends": "named_loss", "accepted_by": "rec-5984"})
    build({"outcome": "expired", "ends": "named_loss", "accepted_by": "dec:250"})
    for bad in (
        {"outcome": "x", "ends": "named_loss"},
        {"outcome": "x", "ends": "named_loss", "bound": _BOUND, "accepted_by": "rec-1"},
        {"outcome": "x", "ends": "delivered", "bound": _BOUND},
        {"outcome": "x", "ends": "red", "accepted_by": "rec-1"},
        {"outcome": "x", "ends": "named_loss", "accepted_by": "Decision 250"},
        {"outcome": "x", "ends": "named_loss", "accepted_by": "rec-12a"},
    ):
        with pytest.raises(ValidationError):
            build(bad)


def test_failing_step_rejects_a_boolean() -> None:
    row = {"outcome": "x", "ends": "named_loss", "bound": {**_BOUND, "failing_step": True}}
    with pytest.raises(ValidationError):
        ItemOutcomes.model_validate(_pipeline(outcomes=[row]))


def test_blank_names_are_refused() -> None:
    with pytest.raises(ValidationError):
        ItemOutcomes.model_validate(_pipeline(outcomes=[{"outcome": " ", "ends": "delivered"}]))
    with pytest.raises(ValidationError):
        ItemOutcomes.model_validate(
            _pipeline(outcomes=[{"outcome": "x", "ends": "named_loss", "bound": {**_BOUND, "limit": " "}}])
        )


def test_pipeline_true_requires_keys() -> None:
    ItemOutcomes.model_validate(_pipeline())
    for key in ("outcomes", "denominator", "reconcile_step"):
        data = _pipeline()
        data.pop(key)
        with pytest.raises(ValidationError):
            ItemOutcomes.model_validate(data)
    with pytest.raises(ValidationError):
        ItemOutcomes.model_validate(_pipeline(outcomes=[]))


def test_drain_measured_shape() -> None:
    drain = {"arrival_per_day": "100", "capacity_per_pass": "200", "passes_per_day": "1", "deadline": "24h"}
    ItemOutcomes.model_validate(
        _pipeline(drain={**drain, "measured": ["16 gh-cron-gap-hours 2026-12-03", "1 assumed -> daily reconcile"]})
    )
    for bad in (["sixteen hours"], ["16 gh-cron-gap-hours"], ["assumed -> check"]):
        with pytest.raises(ValidationError):
            ItemOutcomes.model_validate(_pipeline(drain={**drain, "measured": bad}))


def test_plan_document_carries_ledger() -> None:
    for version in (7, 3):
        doc = PlanDocument.model_validate(
            {
                "schema_version": version,
                "handoff_policy": {"full_validation_required_before_commit": True, "timeout_disposition": "blocked"},
                "slug": "ledger-fixture",
                "intent": "fixture",
                "plan_type": "IMPLEMENTATION",
                "verification_tier": "V2",
                "plan_path": "docs/plans/PLAN-ledger-fixture.yaml",
                "phase": "fixture",
                "scope": [{"file": "scripts/x.py", "action": "Modify", "purpose": "x"}],
                "acceptance_criteria": ["a"],
                "verification_plan": [
                    {
                        "step": 1,
                        "phase": "pre-deploy",
                        "action": "a",
                        "command": "true",
                        "expected": "e",
                        "fix_if": "f",
                        "hermetic": True,
                        **({"expected_literals": []} if version >= 5 else {}),
                    }
                ],
                "execution_steps": ["s"],
                "item_outcomes": _pipeline(),
            }
        )
        assert doc.item_outcomes is not None and doc.item_outcomes.pipeline is True


def test_contract_enums_equal_model_literals() -> None:
    grammar = yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))["grammar"]
    assert set(grammar["outcome_row"]["ends"]) == set(model.OutcomeEnds.__args__)
    assert set(grammar["bound_kinds"]) == set(model.BoundKind.__args__)
