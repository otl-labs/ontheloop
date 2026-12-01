"""scripts/roadmap/vp_evidence.py: the pre-merge evidence set and the PR-body pending block (rec-5855)."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.roadmap.plan_document import PlanDocument
from scripts.roadmap.vp_evidence import after_merge_steps, main, pending_block, pre_merge_post_deploy_steps
from tests.fixtures.plan_document_helpers import _mutate


def _step(n: int, phase: str, **extra: object) -> dict:
    return {"step": n, "phase": phase, "action": "a", "command": "echo ok", "expected": "ok", "fix_if": "f", **extra}


def _doc(tier: str, steps: list[dict]) -> PlanDocument:
    return PlanDocument.model_validate(_mutate(verification_tier=tier, verification_plan=steps))


_MARK = {"after_merge": True, "after_merge_reason": "runs only after merge"}


def test_all_after_merge_plan_needs_no_pre_merge_evidence() -> None:
    doc = _doc("V3", [_step(1, "pre-deploy"), _step(2, "post-deploy", **_MARK), _step(3, "post-deploy", **_MARK)])
    assert after_merge_steps(doc) == [2, 3]
    assert pre_merge_post_deploy_steps(doc) == []
    assert pending_block(doc) == "## Post-merge verification\nstep 2 | after_merge | pending\nstep 3 | after_merge | pending"
    assert pending_block(_doc("V3", [_step(1, "pre-deploy")])) == ""


def test_unmarked_post_deploy_step_still_needs_pre_merge_evidence() -> None:
    doc = _doc("V3", [_step(1, "pre-deploy"), _step(2, "post-deploy"), _step(3, "post-deploy", **_MARK)])
    assert pre_merge_post_deploy_steps(doc) == [2]
    assert pre_merge_post_deploy_steps(_doc("V2", [_step(1, "post-deploy", **_MARK)])) == []


def test_cli_prints_the_pending_block_and_refuses_an_invalid_plan(tmp_path: Path, capsys) -> None:
    data = _mutate(verification_tier="V3", verification_plan=[_step(1, "post-deploy", **_MARK)])
    good = tmp_path / f"PLAN-{data['slug']}.yaml"
    good.write_text(yaml.dump(data), encoding="utf-8")
    assert main(["--plan", str(good)]) == 0
    assert "step 1 | after_merge | pending" in capsys.readouterr().out

    bad_step = _step(1, "pre-deploy", **_MARK)
    bad = tmp_path / "bad" / good.name
    bad.parent.mkdir()
    bad.write_text(yaml.dump(_mutate(verification_plan=[bad_step])), encoding="utf-8")
    malformed = tmp_path / "malformed" / good.name
    malformed.parent.mkdir()
    malformed.write_text("slug: [unclosed\n", encoding="utf-8")
    mismatch = tmp_path / "PLAN-other-name.yaml"
    mismatch.write_text(yaml.dump(data), encoding="utf-8")
    for path in (bad, malformed, mismatch, tmp_path / "missing" / good.name):
        assert main(["--plan", str(path)]) == 2
    assert capsys.readouterr().err.count("error:") == 4
