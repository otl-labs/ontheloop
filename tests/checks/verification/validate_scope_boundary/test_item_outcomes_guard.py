"""The scope-boundary guard keeps a build from changing its own plan's item_outcomes ledger (rec-5990)."""

from __future__ import annotations

from pathlib import Path

import yaml as _yaml

from scripts.checks.verification.validate_scope_boundary import validate_scope_boundary

from .conftest import _DUMMY_VP_STEP, _commit_all, _git, _init_repo, _plan_dict, _write_contract, _write_plan

_CONTRACT = Path(__file__).resolve().parents[4] / "docs" / "contracts" / "implement-scope-boundary.yaml"
_SCOPE = [{"file": "scripts/foo.py", "action": "Modify", "purpose": "x"}]
_RED = {"outcome": "late", "ends": "red"}
_LOSS = {"outcome": "late", "ends": "named_loss", "accepted_by": "rec-1"}


def _ledger(outcome: dict) -> dict:
    return {"pipeline": True, "outcomes": [outcome], "denominator": "outside count", "reconcile_step": 1}


def _run(tmp_path: Path, base_ledger: dict, working_ledger: dict) -> list[str]:
    contract = _yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))["sanction_rows"]
    repo = tmp_path / "repo"
    _init_repo(repo)
    _write_contract(repo, {"implementing_plan_bookkeeping": contract["implementing_plan_bookkeeping"]})
    _write_plan(repo, "ledger-guard", _SCOPE, [_DUMMY_VP_STEP], declared=False)
    rel = "docs/plans/PLAN-ledger-guard.yaml"
    base = _plan_dict("ledger-guard", _SCOPE, [_DUMMY_VP_STEP], declared=False)
    base["item_outcomes"] = base_ledger
    (repo / rel).write_text(_yaml.dump(base), encoding="utf-8")
    base_sha = _commit_all(repo, "base")
    _git(repo, ["update-ref", "refs/remotes/origin/main", base_sha])
    working = _plan_dict("ledger-guard", _SCOPE, [_DUMMY_VP_STEP], declared=True)
    working["item_outcomes"] = working_ledger
    (repo / rel).write_text(_yaml.dump(working), encoding="utf-8")
    _commit_all(repo, "declare")
    failed: list[str] = []
    validate_scope_boundary(failed, changed_files=[rel, "scripts/foo.py"], root=repo)
    return failed


def test_a_build_cannot_change_its_ledger(tmp_path: Path) -> None:
    failed = _run(tmp_path, _ledger(_RED), _ledger(_LOSS))
    assert any("prohibited plan-field edit" in f and "item_outcomes" in f for f in failed)

    contract = _yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))
    procedure = contract["sanction_rows"]["implementing_plan_bookkeeping"]["amendment_procedure"]
    assert "item_outcomes" in procedure


def test_unchanged_ledger_passes(tmp_path: Path) -> None:
    failed = _run(tmp_path, _ledger(_RED), _ledger(_RED))
    assert not any("item_outcomes" in f for f in failed)
