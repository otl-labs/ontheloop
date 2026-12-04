"""The post-merge proof legs of scripts.session.merge_step (docs/contracts/post-merge-proof.yaml).

Kept beside merge_step.py as merge_step_landed.py is, so merge_step's own mirror test file stays under its SLOC ceiling.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.checks import _common
from scripts.checks.verification import post_merge_proof, proof_file


def expected(plan: dict[str, Any], root: Path, base: str, head: str) -> list[str]:
    """The trailer recs the merge must carry: merge_step's declared gate around post_merge_proof.expected_trailer."""
    if not plan.get("implementation_declared"):
        return []
    slug = str(plan.get("slug"))
    return post_merge_proof.expected_trailer(
        plan, proof_file.load_at(root, base, slug)[0], proof_file.load_at(root, head, slug)[0]
    )


def _not_open(ids: list[str], fetch: Callable[[list[str]], list[dict[str, Any]]], label: str) -> list[str]:
    try:
        rows = fetch(ids)
    except Exception as exc:  # noqa: BLE001 -- an unreachable reader refuses
        return [f"PREMERGE PROOF reader unavailable ({label}): {exc}"]
    status = {r.get("id"): r.get("status") for r in rows}
    return [
        f"PREMERGE PROOF {rec} is not open ({label}: status={status.get(rec)})" for rec in ids if status.get(rec) != "open"
    ]


def premerge_refusals(
    plan: dict[str, Any], root: Path, base: str, head: str, fetch: Callable[[list[str]], list[dict[str, Any]]]
) -> list[str]:
    """Printable refusal lines; the warehouse is read only for an open-row rec or a gated declaring diff."""
    slug = str(plan.get("slug"))
    rel = proof_file.plan_rel(slug)
    lines: list[str] = []
    if not proof_file.is_proof_gated(plan):
        return lines
    proof = proof_file.load_at(root, head, slug)[0] or {}
    owed = [
        str(r["rec"])
        for r in proof.get("rows") or []
        if isinstance(r, dict) and r.get("result") in ("FAIL", "UNPROVEN") and r.get("rec")
    ]
    if owed:
        lines += _not_open(owed, fetch, "proof row")
    declared_now = _common._plan_declared_at_ref(rel, root, head)
    if declared_now and not _common._plan_declared_at_ref(rel, root, base):
        bundled = [str(r) for r in plan.get("bundled_recommendations") or []]
        if bundled:
            lines += _not_open(bundled, fetch, "bundled")
    if not declared_now:
        scope = {s["file"] for s in plan.get("scope") or [] if isinstance(s, dict) and isinstance(s.get("file"), str)}
        changed = set(proof_file._git(root, "diff", "--name-only", base, head).stdout.split())
        if changed & (scope - {rel}):
            lines.append(
                f"PREMERGE UNDECLARED {slug}: implementation_declared is false at {head} -- set it ('Run the full gate "
                "locally first' item 3), commit, re-run CI; a proof-gated build carries no trailer but must declare"
            )
    return lines


def recover_admits(slug: str, sha: str, root: Path) -> bool:
    """True for the plan's first all-PASS proof merge, declared on both sides."""
    rel = proof_file.plan_rel(slug)
    return (
        _common._plan_declared_at_ref(rel, root, sha)
        and _common._plan_declared_at_ref(rel, root, f"{sha}^")
        and proof_file.first_all_pass(root, f"{sha}^", sha, slug)
    )


def premerge_ok(
    plan: dict[str, Any], root: Path, base: str, head: str, fetch: Callable[[list[str]], list[dict[str, Any]]]
) -> bool:
    """Print each refusal line; True when there is none."""
    lines = premerge_refusals(plan, root, base, head, fetch)
    for line in lines:
        print(line)
    return not lines
