"""The scope-boundary guard keeps a build from marking its own verification steps after_merge (rec-5855)."""

from __future__ import annotations

from pathlib import Path

import yaml as _yaml

from scripts.checks.verification.validate_scope_boundary import validate_scope_boundary

from .conftest import _DUMMY_VP_STEP, _commit_all, _git, _init_repo, _plan_dict, _write_contract, _write_plan

_REPO_ROOT = Path(__file__).resolve().parents[4]
_CONTRACT = _REPO_ROOT / "docs" / "contracts" / "implement-scope-boundary.yaml"
_SCOPE = [{"file": "scripts/foo.py", "action": "Modify", "purpose": "x"}]


def _real_rows() -> dict:
    rows = _yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))["sanction_rows"]
    return {"implementing_plan_bookkeeping": rows["implementing_plan_bookkeeping"]}


def _step(step: int, **extra: object) -> dict:
    return {**_DUMMY_VP_STEP, "step": step, "phase": "post-deploy", **extra}


def _run(tmp_path: Path, base_steps: list[dict], working_steps: list[dict]) -> list[str]:
    repo = tmp_path / "repo"
    _init_repo(repo)
    _write_contract(repo, _real_rows())
    _write_plan(repo, "am-guard", _SCOPE, base_steps, declared=False)
    base_sha = _commit_all(repo, "base")
    _git(repo, ["update-ref", "refs/remotes/origin/main", base_sha])
    rel = "docs/plans/PLAN-am-guard.yaml"
    plan = _plan_dict("am-guard", _SCOPE, working_steps, declared=True)
    (repo / rel).write_text(_yaml.dump(plan), encoding="utf-8")
    _commit_all(repo, "declare")
    failed: list[str] = []
    validate_scope_boundary(failed, changed_files=[rel, "scripts/foo.py"], root=repo)
    return failed


def test_a_build_cannot_mark_a_base_step_after_merge(tmp_path: Path) -> None:
    marked = _step(1, after_merge=True, after_merge_reason="runs only after merge")
    failed = _run(tmp_path / "flag", [_step(1)], [marked])
    assert any("prohibited plan-field edit" in f and "after_merge" in f for f in failed)

    reworded = _step(1, after_merge=True, after_merge_reason="a different reason")
    failed = _run(tmp_path / "reason", [marked], [reworded])
    assert any("prohibited plan-field edit" in f and "after_merge_reason" in f for f in failed)

    contract = _yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))
    procedure = contract["sanction_rows"]["implementing_plan_bookkeeping"]["amendment_procedure"]
    assert "after_merge" in procedure and "loosened assertion" in procedure


def test_a_build_cannot_add_a_step_marked_after_merge(tmp_path: Path) -> None:
    added = _step(2, after_merge=True, after_merge_reason="runs only after merge")
    failed = _run(tmp_path, [_step(1)], [_step(1), added])
    assert any("prohibited plan-field edit" in f and "step 2 added with after_merge" in f for f in failed)
