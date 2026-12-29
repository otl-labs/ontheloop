"""validate_scope_boundary over a batched range: union run vs per-commit legs (rec-5987, Decision 254)."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

from scripts.checks import _common, _range_legs, registry

from .conftest import _commit_all, _git, _init_repo, _write_contract, _write_plan, validate_scope_boundary

_CHECK = "validate_scope_boundary"


def _scope(file: str) -> list[dict]:
    return [{"file": file, "action": "Modify", "purpose": "x"}]


def _run_in_process(repo: Path, parent: str, commit: str) -> list[str]:
    """What one leg (or a union run when `commit` is the head) reports: the real check at `commit` against `parent`."""
    _git(repo, ["checkout", "-q", "--detach", commit])
    _git(repo, ["update-ref", "refs/remotes/origin/main", commit])
    env = {"GITHUB_EVENT_NAME": "push", _common.FULL_TIER_PREV_ENV: parent}
    failed: list[str] = []
    with mock.patch.dict(os.environ, env), mock.patch.object(_common, "ROOT", repo, create=True):
        validate_scope_boundary(failed)
    return failed


def _one_leg_at_a_time(fake_leg: Callable[..., Any]) -> Any:
    """These fake legs share one checkout and this process's environment; a real leg has its own clone and process."""
    return mock.patch.multiple(_range_legs, _run_leg=fake_leg, _RUN=None, LEG_WORKERS=1)


def _legs(repo: Path, pairs: list[tuple[str, str]]) -> list[str]:
    def fake_leg(root: Path, parent: str, commit: str, names: list[str], timeout: float):
        failed = _run_in_process(repo, parent, commit)
        return {_CHECK: {"failed": failed, "declaration": None, "failure_detail": None}}

    out: list[str] = []
    with _one_leg_at_a_time(fake_leg):
        run = _range_legs._ensure_run(repo, pairs, [_CHECK])
        _range_legs._compose(_CHECK, run, out)
    return out


def _batch(tmp_path: Path, build: str, extra_commit: dict[str, str] | None = None) -> tuple[Path, str, list[tuple[str, str]]]:
    repo = tmp_path / "repo"
    _init_repo(repo)
    _write_contract(repo)
    _write_plan(repo, "plan-b", _scope("scripts/b.py"), declared=False)
    if build == "cross":
        _write_plan(repo, "plan-a", _scope("scripts/a.py"), declared=False)
    (repo / "scripts").mkdir()
    (repo / "scripts/a.py").write_text("a\n", encoding="utf-8")
    (repo / "scripts/b.py").write_text("b\n", encoding="utf-8")
    (repo / "scripts/other.py").write_text("o\n", encoding="utf-8")
    base = _commit_all(repo, "base")
    if build == "unrelated":
        _write_plan(repo, "plan-a", _scope("scripts/a.py"), declared=False)
        m1 = _commit_all(repo, "plan pr for a")
        _write_plan(repo, "plan-a", _scope("scripts/a.py"), declared=True)
        (repo / "scripts/a.py").write_text("a2\n", encoding="utf-8")
        m2 = _commit_all(repo, "build a")
        (repo / "scripts/other.py").write_text("o2\n", encoding="utf-8")
        m3 = _commit_all(repo, "unrelated edit")
    else:
        _write_plan(repo, "plan-a", _scope("scripts/a.py"), declared=True)
        (repo / "scripts/a.py").write_text("a2\n", encoding="utf-8")
        (repo / "scripts/b.py").write_text("b2\n", encoding="utf-8")
        m1 = _commit_all(repo, "build a, also touching plan b's file")
        _write_plan(repo, "plan-b", _scope("scripts/b.py"), declared=True)
        m2 = _commit_all(repo, "build b")
        return repo, base, [(base, m1), (m1, m2)]
    pairs = [(base, m1), (m1, m2), (m2, m3)]
    return repo, base, pairs


def test_multi_merge_range_matches_per_merge_verdicts(tmp_path: Path) -> None:
    repo, base, pairs = _batch(tmp_path, "unrelated")
    singles = [_run_in_process(repo, parent, commit) for parent, commit in pairs]
    union = _run_in_process(repo, base, pairs[-1][1])
    assert union, "the union run must red: a build merge plus an unrelated edit in one batch"
    legs = _legs(repo, pairs)
    expected = [f"[range leg {c[:8]}] {label}" for (_p, c), labels in zip(pairs, singles, strict=True) for label in labels]
    assert legs == expected
    assert legs == []


def test_build_touching_another_plans_scope_reds_under_legs(tmp_path: Path) -> None:
    repo, base, pairs = _batch(tmp_path, "cross")
    union = _run_in_process(repo, base, pairs[-1][1])
    legs = _legs(repo, pairs)
    assert union == [], "the union of both plans' scopes hides the cross-plan edit"
    first = pairs[0][1][:8]
    assert any(label.startswith(f"[range leg {first}]") and "scripts/b.py" in label for label in legs), legs


def test_plan_pr_and_its_build_resolve_per_commit(tmp_path: Path) -> None:
    repo, _base, pairs = _batch(tmp_path, "unrelated")
    assert _run_in_process(repo, *pairs[0]) == []
    assert _run_in_process(repo, *pairs[1]) == []
    assert _legs(repo, pairs[:2]) == []


def test_vp_replay_budget_is_per_leg(tmp_path: Path) -> None:
    repo, _base, pairs = _batch(tmp_path, "unrelated")
    dispatched: list[str] = []

    def fake_leg(root: Path, parent: str, commit: str, names: list[str], timeout: float):
        dispatched.append(commit)
        assert names == ["validate_vp_replay"] and timeout <= _range_legs.LEG_TIMEOUT_S
        return {"validate_vp_replay": {"failed": [], "declaration": None, "failure_detail": None}}

    with _one_leg_at_a_time(fake_leg):
        _range_legs._ensure_run(repo, pairs, ["validate_vp_replay"])
    assert dispatched == [commit for _parent, commit in pairs]
    assert registry.resolve("validate_vp_replay").__name__ == "validate_vp_replay"
