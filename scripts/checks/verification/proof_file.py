"""Post-merge proof file reader shared by the rec closer, validate_post_merge_proof and merge_step
(docs/contracts/post-merge-proof.yaml). Dependency-light on purpose: yaml, subprocess, re and
trailer_closure_gate only, so the rec closer's import closure gains one small module."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

from scripts.ops_portal import trailer_closure_gate

PROOF_PATH_RE = trailer_closure_gate.PROOF_PATH_RE
SHA_RE = re.compile(r"[0-9a-f]{40}")
_PLAN_RE = re.compile(r"^docs/plans/PLAN-(?P<slug>[a-z0-9][a-z0-9-]*)[.]yaml$")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")


def proof_rel(slug: str) -> str:
    return f"docs/plans/proof/{slug}.yaml"


def plan_rel(slug: str) -> str:
    return f"docs/plans/PLAN-{slug}.yaml"


def slug_of(path: str) -> str | None:
    """The slug of a path matching the proof grammar, else None."""
    if not PROOF_PATH_RE.match(path):
        return None
    return Path(path).stem


def load_at(root: Path, ref: str, slug: str) -> tuple[dict[str, Any] | None, str | None]:
    """(mapping, None); (None, None) when the file is absent at ref; (None, error) when unreadable."""
    result = _git(root, "show", f"{ref}:{proof_rel(slug)}")
    if result.returncode != 0:
        return None, None
    return parse(result.stdout)


def parse(text: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return None, f"malformed YAML: {exc}"
    if not isinstance(data, dict):
        return None, "proof file is not a mapping"
    return data, None


def gated_steps(plan: dict[str, Any] | None) -> list[int]:
    """Step ids whose after_merge_due_days is an int (never a bool; an explicit null gates nothing)."""
    steps = (plan or {}).get("verification_plan") or []
    found: list[int] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        due = step.get("after_merge_due_days")
        number = step.get("step")
        if isinstance(due, int) and not isinstance(due, bool) and isinstance(number, int) and not isinstance(number, bool):
            found.append(number)
    return found


def is_proof_gated(plan: dict[str, Any] | None) -> bool:
    return bool(gated_steps(plan))


def all_pass(proof: dict[str, Any] | None, steps: list[int]) -> bool:
    if not proof or not steps:
        return False
    rows = proof.get("rows")
    if not isinstance(rows, list):
        return False
    result = {r.get("step"): r.get("result") for r in rows if isinstance(r, dict)}
    return all(result.get(step) == "PASS" for step in steps)


def _plan_at(root: Path, ref: str, slug: str) -> dict[str, Any] | None:
    shown = _git(root, "show", f"{ref}:{plan_rel(slug)}")
    if shown.returncode != 0:
        return None
    try:
        data = yaml.safe_load(shown.stdout)
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def first_all_pass(root: Path, base: str, head: str, slug: str) -> bool:
    """True when the proof file is all-PASS at head and was not at base (the plan read at head)."""
    steps = gated_steps(_plan_at(root, head, slug))
    at_head, _ = load_at(root, head, slug)
    at_base, _ = load_at(root, base, slug)
    return all_pass(at_head, steps) and not all_pass(at_base, steps)


def _proof_paths(changed: set[str] | None) -> list[str]:
    return sorted(p for p in (changed or set()) if PROOF_PATH_RE.match(p))


def fix_sha(commit_sha: str, changed: set[str] | None, root: Path) -> str:
    """The proof file's implementation_merge at commit_sha when the merge changes a proof file, else commit_sha."""
    paths = _proof_paths(changed)
    if len(paths) != 1:
        return commit_sha
    slug = slug_of(paths[0])
    proof, _ = load_at(root, commit_sha, slug) if slug else (None, None)
    merge = (proof or {}).get("implementation_merge")
    return merge if isinstance(merge, str) and SHA_RE.fullmatch(merge) else commit_sha


def _gated_bundlers(root: Path, sha: str) -> dict[str, str] | None:
    """rec id -> slug for every proof-gated plan at sha, or None when the pre-scan cannot be trusted."""
    scan = _git(root, "grep", "-l", "-e", "after_merge_due_days", sha, "--", "docs/plans/PLAN-*.yaml")
    if scan.returncode not in (0, 1):
        return None
    found: dict[str, str] = {}
    for line in scan.stdout.splitlines():
        path = line.split(":", 1)[-1]
        match = _PLAN_RE.match(path)
        if not match:
            continue
        shown = _git(root, "show", f"{sha}:{path}")
        if shown.returncode != 0:
            return None
        try:
            plan = yaml.safe_load(shown.stdout)
        except yaml.YAMLError:
            return None
        if not isinstance(plan, dict):
            return None
        if is_proof_gated(plan):
            for rec in plan.get("bundled_recommendations") or []:
                found[str(rec)] = match.group("slug")
    return found


def closing_refusal(rec_ids: list[str], commit_sha: str, changed: set[str] | None, root: Path) -> list[str]:
    """The trailer recs to leave open. Fails closed (every id) on any unreadable input."""
    ids = list(rec_ids)
    if _git(root, "rev-parse", "--verify", "-q", f"{commit_sha}^{{commit}}").returncode != 0:
        return ids
    bundlers = _gated_bundlers(root, commit_sha)
    if bundlers is None:
        return ids
    paths = _proof_paths(changed)
    if len(paths) > 1:
        return ids
    if not paths:
        return [r for r in ids if r in bundlers]
    slug = slug_of(paths[0])
    plan = _plan_at(root, commit_sha, slug) if slug else None
    proof, _ = load_at(root, commit_sha, slug) if slug else (None, None)
    merge = (proof or {}).get("implementation_merge")
    if slug is None or not is_proof_gated(plan) or proof is None or not (isinstance(merge, str) and SHA_RE.fullmatch(merge)):
        return ids
    own = {str(r) for r in (plan or {}).get("bundled_recommendations") or []}
    first = first_all_pass(root, f"{commit_sha}^", commit_sha, slug)
    return [r for r in ids if r not in own or not first]
