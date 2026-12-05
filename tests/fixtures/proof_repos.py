"""Fixture builders for the post-merge proof tests: a repo whose `demo` plan is proof-gated, built (flipped with code)
on main, with helpers to write a proof file. Test-only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from tests.fixtures import merge_step_repos as fx

SLUG = "demo"
PLAN = fx.plan_rel(SLUG)
PROOF = f"docs/plans/proof/{SLUG}.yaml"
CONTRACT = "docs/contracts/post-merge-proof.yaml"
RUN_URL = "https://github.com/otl-labs/ontheloop/actions/runs/123456"
AT = "2026-12-02T10:00:00Z"
ROADMAP = "docs/ROADMAP-PLATFORM.yaml"


def plan_mapping(*, declared: bool, gated: bool = True, bundled: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    step: dict[str, Any] = {"step": 1, "after_merge": True}
    if gated:
        step["after_merge_due_days"] = 7
    return {
        "slug": SLUG,
        "bundled_recommendations": ["rec-1"] if bundled is None else bundled,
        "implementation_declared": declared,
        "scope": [{"file": "src.py"}, {"file": PLAN}],
        "verification_plan": [step],
        **extra,
    }


def write_plan(repo: Path, **kwargs: Any) -> None:
    fx.write(repo, PLAN, yaml.safe_dump(plan_mapping(**kwargs), sort_keys=False))


def row(step: int = 1, result: str = "PASS", sha: str | None = None, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"step": step, "result": result, "at": AT}
    if result in ("PASS", "FAIL"):
        base |= {"sha": sha, "evidence_url": RUN_URL}
    if result in ("FAIL", "UNPROVEN"):
        base["rec"] = "rec-9"
    return base | extra


def proof_text(impl: str, rows: list[dict[str, Any]], plan: str = SLUG) -> str:
    return yaml.safe_dump({"plan": plan, "implementation_merge": impl, "rows": rows}, sort_keys=False)


def write_proof(repo: Path, impl: str, rows: list[dict[str, Any]], plan: str = SLUG) -> None:
    fx.write(repo, PROOF, proof_text(impl, rows, plan))


def commit(repo: Path, message: str = "change") -> str:
    fx.git(repo, "add", "-A")
    fx.git(repo, "commit", "-m", message)
    return fx.git(repo, "rev-parse", "HEAD")


def make_built_repo(tmp_path: Path, monkeypatch, *, gated: bool = True) -> tuple[Path, str]:  # noqa: ANN001
    """main holds the contract, the plan undeclared and a seed; one build commit adds src.py and flips the plan."""
    fx.clear_ci_env(monkeypatch)
    repo = fx.make_repo(tmp_path)
    fx.write(repo, CONTRACT, (fx.REAL_ROOT / CONTRACT).read_text(encoding="utf-8"))
    write_plan(repo, declared=False, gated=gated)
    commit(repo, "plan and contract")
    fx.write(repo, "src.py", "x = 1\n")
    write_plan(repo, declared=True, gated=gated)
    build = commit(repo, "build")
    fx.push_main(repo)
    return repo, build
