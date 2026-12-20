"""A `requires` entry's `alternatives` meet the obligation (rec-6310)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from scripts.roadmap import plan_obligations

_PRIMARY = "config/ci_rca/taxonomy.yaml"
_ALTERNATIVE = "ontheloop/ci_rca/taxonomy.yaml"


def _rules(alternatives: Any = None) -> list[dict[str, Any]]:
    requirement: dict[str, Any] = {"label": "taxonomy row", "path_template": _PRIMARY}
    if alternatives is not None:
        requirement["alternatives"] = alternatives
    return [
        {
            "trigger": {"file_pattern": r"^scripts/checks/(?P<domain>[^/]+)/validate_x\.py$", "action": "Create"},
            "requires": [requirement],
        }
    ]


def _scope(*extra: str) -> list[dict[str, str]]:
    rows = [{"file": "scripts/checks/roadmap/validate_x.py", "action": "Create", "purpose": "p"}]
    return rows + [{"file": f, "action": "Modify", "purpose": "p"} for f in extra]


def test_an_alternative_path_meets_the_requirement() -> None:
    assert plan_obligations._derive_findings(_scope(_ALTERNATIVE), _rules([_ALTERNATIVE])) == []
    assert plan_obligations._derive_findings(_scope(_PRIMARY), _rules([_ALTERNATIVE])) == []


def test_neither_part_in_scope_is_flagged_naming_both() -> None:
    (finding,) = plan_obligations._derive_findings(_scope(), _rules([_ALTERNATIVE]))
    assert f"({_PRIMARY} or {_ALTERNATIVE})" in finding


def test_without_alternatives_an_alternative_path_does_not_count() -> None:
    assert len(plan_obligations._derive_findings(_scope(_ALTERNATIVE), _rules())) == 1


def test_alternatives_grammar_refuses_a_non_list(tmp_path: Path) -> None:
    for bad in ("not-a-list", [], [""], [1]):
        requirement = {"label": "x", "path_template": "a", "alternatives": bad}
        contract = {"registration_surfaces": {"rule": {"requires": [requirement]}}}
        path = tmp_path / "contract.yaml"
        path.write_text(yaml.safe_dump(contract), encoding="utf-8")
        findings = plan_obligations.validate_obligation_grammar(path)
        assert any("alternatives must be a non-empty list" in f for f in findings), (bad, findings)
