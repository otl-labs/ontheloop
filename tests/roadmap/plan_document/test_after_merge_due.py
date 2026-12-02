"""after_merge_due_days on a verification step, and the planning template that names it (rec-5862)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from scripts.roadmap.plan_document import PlanDocument
from tests.fixtures.plan_document_helpers import REPO_ROOT, _mutate

_MARK = {"after_merge": True, "after_merge_reason": "runs only after merge"}


def _vp(**extra: object) -> dict:
    step = {"step": 1, "phase": "post-deploy", "action": "a", "command": "echo ok", "expected": "ok", "fix_if": "f"}
    return _mutate(verification_plan=[{**step, **extra}])


def test_due_days_refused_without_after_merge() -> None:
    with pytest.raises(ValidationError, match=r"verification step 1: after_merge_due_days requires after_merge: true"):
        PlanDocument.model_validate(_vp(after_merge_due_days=7))
    assert PlanDocument.model_validate(_vp(after_merge_due_days=None)).verification_plan[0].after_merge_due_days is None
    ok = PlanDocument.model_validate(_vp(**_MARK, after_merge_due_days=7))
    assert ok.verification_plan[0].after_merge_due_days == 7


def test_due_days_bounds() -> None:
    for good in (1, 90):
        assert PlanDocument.model_validate(_vp(**_MARK, after_merge_due_days=good))
    for bad in (0, 91, True, "7", 7.5):
        with pytest.raises(ValidationError):
            PlanDocument.model_validate(_vp(**_MARK, after_merge_due_days=bad))


def test_planning_template_names_due_days() -> None:
    text = (REPO_ROOT / ".claude" / "skills" / "planning" / "SKILL.md").read_text(encoding="utf-8")
    assert "after_merge_due_days: 1-90" in text
