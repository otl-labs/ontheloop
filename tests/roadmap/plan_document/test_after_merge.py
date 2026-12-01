"""after_merge / after_merge_reason on a verification step, and the planning template that names them (rec-5855)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from scripts.roadmap.plan_document import PlanDocument, load
from tests.fixtures.plan_document_helpers import REPO_ROOT, _mutate


def _vp(**extra: object) -> dict:
    step = {"step": 1, "phase": "post-deploy", "action": "a", "command": "echo ok", "expected": "ok", "fix_if": "f"}
    return _mutate(verification_plan=[{**step, **extra}])


def test_after_merge_needs_post_deploy_and_a_reason() -> None:
    doc = PlanDocument.model_validate(_vp(after_merge=True, after_merge_reason="runs only after merge"))
    assert doc.verification_plan[0].after_merge is True
    assert PlanDocument.model_validate(_vp()).verification_plan[0].after_merge is False
    refused = [
        _vp(phase="pre-deploy", after_merge=True, after_merge_reason="r"),
        _vp(after_merge=True),
        _vp(after_merge=True, after_merge_reason="   "),
        _vp(after_merge_reason="r"),
        _vp(after_merge_reason="  "),
        _vp(after_merge="yes", after_merge_reason="r"),
        _vp(after_merge=1, after_merge_reason="r"),
    ]
    for data in refused:
        with pytest.raises(ValidationError):
            PlanDocument.model_validate(data)


def test_every_plan_on_disk_still_validates() -> None:
    plans = sorted((REPO_ROOT / "docs" / "plans").glob("PLAN-*.yaml"))
    assert len(plans) > 50
    for path in plans:
        load(path)


def test_planning_template_names_both_fields() -> None:
    text = (REPO_ROOT / ".claude" / "skills" / "planning" / "SKILL.md").read_text(encoding="utf-8")
    assert "after_merge: false" in text
    assert "after_merge_reason: null" in text
