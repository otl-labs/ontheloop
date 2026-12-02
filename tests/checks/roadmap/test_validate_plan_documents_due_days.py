"""validate_plan_documents calls the after_merge_due_days whole-repo check (rec-5862)."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks.roadmap import _plan_rescout_wiring
from scripts.checks.roadmap.validate_plan_documents import validate_plan_documents
from scripts.roadmap import vp_evidence


def _plan(steps: list[dict]) -> dict:
    return {
        "schema_version": 4,
        "handoff_policy": {"full_validation_required_before_commit": True, "timeout_disposition": "blocked"},
        "slug": "due-fixture",
        "intent": "Exercise the due-days check.",
        "plan_type": "IMPLEMENTATION",
        "verification_tier": "V2",
        "plan_path": "docs/plans/PLAN-due-fixture.yaml",
        "phase": "test",
        "scope": [{"file": "tests/example.py", "action": "Modify", "purpose": "Change."}],
        "acceptance_criteria": ["Covered."],
        "verification_plan": steps,
        "execution_steps": ["Implement."],
    }


def _step(**extra: object) -> dict:
    base = {"step": 1, "phase": "post-deploy", "action": "a", "command": "echo ok", "expected": "ok", "fix_if": "f"}
    return {**base, **extra}


def _run(tmp_path: Path, data: dict, monkeypatch, capsys) -> tuple[list[str], str]:
    monkeypatch.setattr(_plan_rescout_wiring, "run", lambda **_: ([], [], " re-scout barrier: stubbed"))
    (tmp_path / "PLAN-due-fixture.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    failed: list[str] = []
    validate_plan_documents(failed, plans_dir=tmp_path, added_plan_names=set())
    return failed, capsys.readouterr().out


def test_after_merge_step_without_due_days_fails_the_check(tmp_path: Path, monkeypatch, capsys) -> None:
    mark = {"after_merge": True, "after_merge_reason": "after merge"}
    failed, out = _run(tmp_path, _plan([_step(**mark)]), monkeypatch, capsys)
    assert failed == ["Plan document schema validation"]
    assert "verification step 1 is after_merge but has no after_merge_due_days" in out


def test_fixture_dir_ignores_the_real_exempt_list(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(vp_evidence, "parse_exempt", lambda _text: (("ghost-plan", 1),))
    failed, out = _run(tmp_path, _plan([_step()]), monkeypatch, capsys)
    assert failed == [], out
