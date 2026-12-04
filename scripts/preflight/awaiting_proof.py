"""Awaiting-proof preflight bucket: merged proof-gated plans whose post-merge proof is not yet all-PASS.

Git-local and read-only. ``preflight_bucket`` never raises; /orient renders it (docs/contracts/post-merge-proof.yaml).
"""

from __future__ import annotations

import subprocess
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from scripts.checks.verification import proof_file
from scripts.contract_rules import parse_yaml
from scripts.preflight import _common

_DECLARED = "implementation_declared: true"
_NEEDLES = ("after_merge_due_days", _DECLARED)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _commit_date(root: Path, sha: str | None) -> date | None:
    if not sha:
        return None
    shown = _git(root, "show", "-s", "--format=%cI", f"{sha}^{{commit}}")
    if shown.returncode != 0:
        return None
    try:
        return datetime.fromisoformat(shown.stdout.strip()).astimezone(timezone.utc).date()
    except ValueError:
        return None


def _flip_ref(root: Path) -> str:
    return "origin/main" if _git(root, "rev-parse", "--verify", "-q", "origin/main").returncode == 0 else "HEAD"


def _declared_at(root: Path, ref: str, rel: str) -> bool:
    shown = _git(root, "show", f"{ref}:{rel}")
    return shown.returncode == 0 and _DECLARED in shown.stdout


def _flip(root: Path, rel: str) -> str | None:
    """The latest first-parent commit whose plan reads declared while its parent does not (text match, no YAML parse:
    implementation_flip parses every commit in pure Python, which the preflight YAML budget charges)."""
    log = _git(root, "log", "--first-parent", "--format=%H", f"-S{_DECLARED}", _flip_ref(root), "--", rel)
    for sha in log.stdout.split() if log.returncode == 0 else []:
        if _declared_at(root, sha, rel) and not _declared_at(root, f"{sha}^", rel):
            return sha
    return None


def _due_days(plan: dict[str, Any]) -> dict[int, int]:
    days: dict[int, int] = {}
    for step in plan.get("verification_plan") or []:
        if isinstance(step, dict) and step.get("step") in proof_file.gated_steps({"verification_plan": [step]}):
            days[step["step"]] = step["after_merge_due_days"]
    return days


def _entry(root: Path, slug: str, plan: dict[str, Any], today: date) -> dict[str, Any] | None:
    gated = proof_file.gated_steps(plan)
    proof, error = proof_file.load_at(root, "HEAD", slug)
    if error:
        return {"slug": slug, "merged_at": None, "steps": [], "error": f"proof file unreadable: {error}"}
    if proof_file.all_pass(proof, gated):
        return None
    merge = (proof or {}).get("implementation_merge")
    base = merge if isinstance(merge, str) and merge else None
    if base is None:
        base = _flip(root, proof_file.plan_rel(slug))
    merged_at = _commit_date(root, base)
    rows = {r.get("step"): r for r in (proof or {}).get("rows") or [] if isinstance(r, dict)}
    days = _due_days(plan)
    steps: list[dict[str, Any]] = []
    for number in gated:
        row = rows.get(number) or {}
        if row.get("result") == "PASS":
            continue
        due = merged_at.toordinal() + days[number] if merged_at else None
        due_date = date.fromordinal(due) if due else None
        steps.append(
            {
                "step": number,
                "due": due_date.isoformat() if due_date else None,
                "overdue": today > due_date if due_date else None,
                "result": row.get("result"),
                "rec": row.get("rec"),
            }
        )
    return {"slug": slug, "merged_at": merged_at.isoformat() if merged_at else None, "steps": steps}


def preflight_bucket(root: Path | None = None, today: date | None = None) -> dict[str, Any]:
    try:
        root = root or _common.ROOT
        today = today or datetime.now(timezone.utc).date()
        plans: list[dict[str, Any]] = []
        for path in sorted((root / "docs" / "plans").glob("PLAN-*.yaml")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if not all(needle in text for needle in _NEEDLES):
                continue
            slug = path.stem.removeprefix("PLAN-")
            try:
                plan = parse_yaml(text)
            except Exception as exc:  # noqa: BLE001 -- listed with an error, never dropped
                plans.append({"slug": slug, "merged_at": None, "steps": [], "error": f"plan unreadable: {type(exc).__name__}"})
                continue
            if not isinstance(plan, dict) or plan.get("implementation_declared") is not True:
                continue
            if not proof_file.is_proof_gated(plan):
                continue
            found = _entry(root, slug, plan, today)
            if found:
                plans.append(found)
        plans.sort(key=lambda p: (p["merged_at"] is None, p["merged_at"] or "", p["slug"]))
        overdue = sum(1 for p in plans for s in p["steps"] if s["overdue"])
        return {"plans": plans, "overdue": overdue}
    except Exception as exc:  # noqa: BLE001 -- the bucket never raises
        return {"error": f"{type(exc).__name__}: {exc}"}
