"""The scope-boundary guard keeps a build from changing its own after_merge_due_days (rec-5862)."""

from __future__ import annotations

from pathlib import Path

import yaml as _yaml

from scripts.checks.verification.validate_scope_boundary import validate_scope_boundary

from .conftest import _DUMMY_VP_STEP, _commit_all, _git, _init_repo, _plan_dict, _write_contract, _write_plan

_CONTRACT = Path(__file__).resolve().parents[4] / "docs" / "contracts" / "implement-scope-boundary.yaml"
_SCOPE = [{"file": "scripts/foo.py", "action": "Modify", "purpose": "x"}]
_MARK = {"after_merge": True, "after_merge_reason": "runs only after merge"}


def _step(**extra: object) -> dict:
    return {**_DUMMY_VP_STEP, "step": 1, "phase": "post-deploy", **extra}


def _run(tmp_path: Path, base_step: dict, working_step: dict) -> list[str]:
    contract = _yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))["sanction_rows"]
    repo = tmp_path / "repo"
    _init_repo(repo)
    _write_contract(repo, {"implementing_plan_bookkeeping": contract["implementing_plan_bookkeeping"]})
    _write_plan(repo, "due-guard", _SCOPE, [base_step], declared=False)
    base_sha = _commit_all(repo, "base")
    _git(repo, ["update-ref", "refs/remotes/origin/main", base_sha])
    rel = "docs/plans/PLAN-due-guard.yaml"
    (repo / rel).write_text(_yaml.dump(_plan_dict("due-guard", _SCOPE, [working_step], declared=True)), encoding="utf-8")
    _commit_all(repo, "declare")
    failed: list[str] = []
    validate_scope_boundary(failed, changed_files=[rel, "scripts/foo.py"], root=repo)
    return failed


def test_a_build_cannot_change_its_due_days(tmp_path: Path) -> None:
    base = _step(**_MARK, after_merge_due_days=7)
    failed = _run(tmp_path, base, _step(**_MARK, after_merge_due_days=30))
    assert any("prohibited plan-field edit" in f and "after_merge_due_days" in f for f in failed)

    contract = _yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))
    procedure = contract["sanction_rows"]["implementing_plan_bookkeeping"]["amendment_procedure"]
    assert "after_merge_due_days" in procedure
