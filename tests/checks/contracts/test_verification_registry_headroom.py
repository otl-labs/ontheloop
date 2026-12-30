"""rec-5937: verification-registry.yaml keeps room below its size caps, because its notes hold rules, not record events."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.checks.structural._classify import compose, effective_lines
from scripts.paths import role
from tests.fixtures.contract_comments import comment_above

ROOT = Path(__file__).resolve().parents[3]
_NAME = "verification-registry.yaml"
_REL = f"docs/contracts/{_NAME}"
_RULE_ANCHORS = (
    "SOLE READ PATH",
    "ONLY IN MEMORY",
    "entries/deprecated/",
    "Decision 235 cl.1",
    "_modified_entries",
    "guard_symbol",
    "GraduationError",
    "LateClosureError",
    "validate_known_red_shrinks",
)
_RESIDUAL_OWNERS = ("rec-2998", "rec-3286", "rec-3776", "rec-4047")
_WORKED_EXAMPLE_PLANS = {"PLAN-project-alignment"}


def _owners() -> str:
    return comment_above((ROOT / _REL).read_text(encoding="utf-8"), "governance_notes")


def _notes() -> str:
    return yaml.safe_load((ROOT / _REL).read_text(encoding="utf-8"))["governance_notes"]


def test_registry_has_headroom() -> None:
    classes = yaml.safe_load(role("structural_size_classes").read_text(encoding="utf-8"))
    budgets = compose(classes, yaml.safe_load(role("structural_size_budgets").read_text(encoding="utf-8")))
    row = next(c for c in budgets["classes"] if c["slug"] == "contracts")
    assert _REL not in budgets["budgets"]
    assert _NAME not in budgets["byte_budgets"]
    assert len((ROOT / _REL).read_bytes()) <= row["max_bytes"] - 4096
    assert effective_lines((ROOT / _REL).read_text(encoding="utf-8")) <= row["limit"] - 20


def test_notes_record_no_plan_events() -> None:
    assert set(re.findall(r"PLAN-[a-z0-9][a-z0-9-]*", _notes() + _owners())) <= _WORKED_EXAMPLE_PLANS


def test_notes_keep_every_rule_and_open_residual() -> None:
    notes = _notes()
    assert [a for a in _RULE_ANCHORS if a not in notes] == []
    assert [a for a in (*_RESIDUAL_OWNERS, "OPEN RESIDUALS") if a not in _owners()] == []
