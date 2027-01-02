"""Post-merge proof check (docs/contracts/post-merge-proof.yaml; Class D evaluator, Decision 168).

A proof-gated plan (a verification step carrying after_merge_due_days) is done only when docs/plans/proof/<slug>.yaml
records a PASS for every such step. Per proof file: shape, implementation merge and row legs. Pull-request legs: one
proof file, only roadmap bookkeeping beside it, and the Resolves trailer only on the diff that first makes every row
PASS. Tree leg (both contexts): the done invariant over declared proof-gated plans.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.checks.verification import post_merge_proof as pmp
from scripts.checks.verification import proof_evidence, proof_file
from scripts.checks.verification.validate_merge_step import _committed_trailer_union
from scripts.paths.roles import role_table
from scripts.roadmap import approved_text_provenance as prov

_UNSET: Any = object()
_CONTRACT_NAME = "post-merge-proof.yaml"


def _roadmap() -> str:
    return role_table()["roadmap"].path


def _plans() -> str:
    return role_table()["plans"].path


def _proof_dir() -> str:
    return f"{_plans()}proof/"


_DONE = ("met", "rehomed")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _yaml_text(text: str) -> dict[str, Any] | None:
    try:
        data = pmp.parse_plan_text(text)
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def _plan_disk(root: Path, slug: str) -> dict[str, Any] | None:
    try:
        return _yaml_text((root / proof_file.plan_rel(slug)).read_text(encoding="utf-8"))
    except OSError:
        return None


def _plan_ref(root: Path, ref: str, slug: str) -> dict[str, Any] | None:
    shown = _git(root, "show", f"{ref}:{proof_file.plan_rel(slug)}")
    return _yaml_text(shown.stdout) if shown.returncode == 0 else None


def _deleted(root: Path, base: str, prefix: str) -> list[str]:
    out = _git(root, "diff", "--name-only", "--no-renames", "--diff-filter=D", base, "--", prefix)
    return out.stdout.split() if out.returncode == 0 else []


def _declared(plan: dict[str, Any] | None) -> bool:
    return bool(plan and plan.get("implementation_declared"))


class _Evidence:
    """The read-back context built once per check run: mode, one shared deadline, named shapes and the getter."""

    def __init__(self, mode: str, shapes: proof_evidence.Shapes) -> None:
        self.mode, self.shapes = mode, shapes
        self.get = proof_evidence.default_get(prov.Deadline(proof_evidence.DEADLINE_SECONDS))


def _evidence_lines(
    slug: str, root: Path, proof: dict[str, Any], base_proof: dict[str, Any] | None, ev: _Evidence
) -> list[str]:
    if ev.mode == prov.SKIP:
        print(f"proof evidence: skip {slug} (push context reads nothing)")
        return []
    merge_time = proof_evidence.merge_committed_at(root, str(proof.get("implementation_merge")))
    if merge_time is None:
        return [f"evidence refused: implementation_merge {proof.get('implementation_merge')!r} has no commit time"]
    old = [r for r in (base_proof or {}).get("rows") or [] if isinstance(r, dict) and r.get("result") == "PASS"]
    lines: list[str] = []
    for row in proof.get("rows") or []:
        if isinstance(row, dict) and row.get("result") == "PASS" and row not in old:
            lines += proof_evidence.refusals(row, merge_time, ev.get, ev.shapes, slug=slug, mode=ev.mode)
    if ev.mode == prov.ENFORCE:
        return lines
    for line in lines:
        print(f"  WARN: {proof_file.proof_rel(slug)}: {line}")
    return []


def _file_leg(
    slug: str, root: Path, base: str, in_push: bool, shapes: list[re.Pattern[str]], ev: _Evidence | None = None
) -> list[str]:
    where = proof_file.proof_rel(slug)
    plan = _plan_disk(root, slug)
    if plan is None:
        return [f"{where}: {proof_file.plan_rel(slug)} is missing or unparseable"]
    if not proof_file.is_proof_gated(plan):
        return [f"{where}: its plan is not proof-gated (no step carries after_merge_due_days)"]
    ref = "HEAD" if in_push else base
    if not _declared(_plan_ref(root, ref, slug)):
        return [f"{where}: its plan is not declared at {'HEAD' if in_push else 'the base'}"]
    try:
        proof, error = proof_file.parse((root / where).read_text(encoding="utf-8"))
    except OSError as exc:
        return [f"{where}: unreadable: {exc}"]
    if proof is None:
        return [f"{where}: {error}"]
    errors = pmp.shape_errors(proof, slug)
    if not errors:
        errors = pmp.implementation_merge_errors(plan, proof, root, ref)
        base_proof = None if in_push else proof_file.load_at(root, base, slug)[0]
        errors += pmp.row_errors(plan, proof, base_proof, root, ref, shapes)
        if ev is not None:
            errors += _evidence_lines(slug, root, proof, base_proof, ev)
    return [f"{where}: {e}" for e in errors]


def _proof_disk(root: Path, slug: str) -> dict[str, Any] | None:
    try:
        return proof_file.parse((root / proof_file.proof_rel(slug)).read_text(encoding="utf-8"))[0]
    except (OSError, UnicodeDecodeError):
        return None


def _gated_declared_at(root: Path, ref: str, slug: str) -> bool:
    plan = _plan_ref(root, ref, slug)
    return _declared(plan) and proof_file.is_proof_gated(plan)


def _roadmap_items(text: str | None) -> dict[str, Any] | None:
    data = _yaml_text(text) if text is not None else None
    items = (data or {}).get("tier_items")
    if not isinstance(items, list):
        return None
    return {str(i["id"]): i for i in items if isinstance(i, dict) and "id" in i}


def _walk_ids(plan: dict[str, Any], item_ids: set[str]) -> set[str]:
    """The tier_item ids the plan's bookkeeping walk identifies (tier-item-lifecycle bookkeeping_walk)."""
    text = " ".join(str(plan.get(k) or "") for k in ("phase", "acceptance_criteria", "context"))
    found = {i for i in item_ids if re.search(rf"(?<![\w.-]){re.escape(i)}(?![\w.]|-[\w])", text)}
    found |= {str(c).split(":", 1)[0] for c in plan.get("closes_criteria") or []}
    return found & item_ids


def _roadmap_leg(slug: str, root: Path, base: str) -> list[str]:
    plan = _plan_disk(root, slug) or {}
    shown = _git(root, "show", f"{base}:{_roadmap()}")
    before = _roadmap_items(shown.stdout if shown.returncode == 0 else None)
    try:
        after = _roadmap_items((root / _roadmap()).read_text(encoding="utf-8"))
    except OSError:
        after = None
    if before is None or after is None:
        return [f"{_roadmap()}: unreadable at the base or HEAD"]
    allowed = _walk_ids(plan, set(before) | set(after))
    errors = [f"{_roadmap()}: tier_item {i} added or removed" for i in sorted(set(before) ^ set(after))]
    errors += [
        f"{_roadmap()}: tier_item {i} changed outside the plan's bookkeeping walk"
        for i in sorted(set(before) & set(after))
        if before[i] != after[i] and i not in allowed
    ]
    return errors


def _pull_request_legs(slug: str, root: Path, base: str, changed: list[str]) -> list[str]:
    errors = [
        f"{p}: a proof PR touches only its proof file and {_roadmap()}"
        for p in changed
        if p not in (proof_file.proof_rel(slug), _roadmap())
    ]
    plan = _plan_disk(root, slug) or {}
    expected = pmp.expected_trailer(plan, proof_file.load_at(root, base, slug)[0], _proof_disk(root, slug))
    found = _committed_trailer_union(root, base)
    if set(found) != set(expected):
        errors.append(f"{proof_file.proof_rel(slug)}: branch-commit Resolves trailers {found} != expected {expected}")
    if _roadmap() in changed:
        errors += _roadmap_leg(slug, root, base)
    return errors


def _anchor(root: Path) -> str | None:
    out = _git(root, "log", "--diff-filter=A", "--format=%H", "--", pmp.contract_path())
    lines = out.stdout.split() if out.returncode == 0 else []
    return lines[0] if lines else None


def _declared_gated(root: Path) -> list[tuple[str, dict[str, Any]]]:
    found = []
    for path in sorted((root / _plans()).glob("PLAN-*.yaml")):
        text = path.read_text(encoding="utf-8")
        if "after_merge_due_days" not in text:
            continue
        plan = _yaml_text(text)
        if _declared(plan) and proof_file.is_proof_gated(plan):
            found.append((path.stem.removeprefix("PLAN-"), plan or {}))
    return found


def _criteria_errors(
    slug: str, flip: str, plan: dict[str, Any], prior: dict[str, Any] | None, items: dict[str, Any]
) -> list[str]:
    """Criteria and items a not-yet-proven plan's walk already marked done (closes_criteria: base union HEAD)."""
    refs = {str(c) for c in plan.get("closes_criteria") or []}
    refs |= {str(c) for c in (prior or {}).get("closes_criteria") or []}
    owned = {r.split(":", 1)[0] for r in refs}
    errors: list[str] = []
    for item_id, item in items.items():
        for crit in item.get("exit_criteria") or []:
            if not isinstance(crit, dict):
                continue
            ref = f"{item_id}:{crit.get('id')}"
            if crit.get("status") in _DONE and (ref in refs or str(crit.get("met_by") or "") in (slug, flip)):
                errors.append(f"{slug}: criterion {ref} reads {crit.get('status')} before its proof file is all-PASS")
        if item_id in owned and item.get("status") == "complete":
            errors.append(f"{slug}: tier_item {item_id} reads complete before its proof file is all-PASS")
    return errors


def _done_invariant(root: Path, base: str) -> tuple[list[str], int]:
    gated = _declared_gated(root)
    if not gated:
        return [], 0
    anchor = _anchor(root)
    if anchor is None:
        return [f"{_CONTRACT_NAME}: its first-add commit does not resolve while declared proof-gated plans exist"], len(gated)
    try:
        items = _roadmap_items((root / _roadmap()).read_text(encoding="utf-8")) or {}
    except OSError:
        items = {}
    errors: list[str] = []
    count = 0
    logs = pmp.plan_logs([proof_file.plan_rel(slug) for slug, _plan in gated], root, "HEAD")
    since_contract = {anchor, *_git(root, "rev-list", "--ancestry-path", f"{anchor}..HEAD").stdout.split()}
    for slug, plan in gated:
        rel = proof_file.plan_rel(slug)
        proof = _proof_disk(root, slug)
        proven = proof_file.all_pass(proof, proof_file.gated_steps(plan))
        # An all-PASS proof file already names the flip (checked when it merged), and no error can follow from it.
        known = (proof or {}).get("implementation_merge") if proven else None
        flip = known or pmp.implementation_flip(rel, root, "HEAD", None if logs is None else logs[rel])
        if flip not in since_contract:
            continue
        count += 1
        if proven:
            continue
        errors += _criteria_errors(slug, flip, plan, _plan_ref(root, base, slug), items)
    if errors:
        errors.append(
            "remedy: the bookkeeping walk moves to the first all-PASS proof PR (tier-item-lifecycle bookkeeping_walk); "
            "a closes_criteria ref met before the build is removed by amending the plan before building"
        )
    return errors, count


def _circular_errors(root: Path, changed_files: list[str], base: str) -> list[str]:
    errors: list[str] = []
    for plan_path in _common.plan_paths_from_changed(changed_files):
        slug = Path(plan_path).stem.removeprefix("PLAN-")
        plan = _plan_disk(root, slug)
        if plan is not None:
            errors += [f"{plan_path}: {m}" for m in pmp.circular_steps(plan)]
            errors += [f"{plan_path}: {m}" for m in pmp.own_rec_read_steps(plan, _plan_ref(root, base, slug))]
    return errors


@registry.register("validate_post_merge_proof", owner="platform")
def validate_post_merge_proof(
    failed: list[str],
    root: Path | None = None,
    base: str | None = None,
    changed: list[str] | None = None,
    push_base: Any = _UNSET,
) -> None:
    """Fail a malformed proof file, a misplaced trailer or a walk read done before its proof is all-PASS.
    `root`, `base`, `changed` and `push_base` are fixture seams; real dispatch derives all four."""
    print("\n=== Post-merge proof validation ===")
    root = root if root is not None else _common.ROOT
    diff_base = base or _common.status_diff_base(root) or "origin/main"
    changed_files = changed if changed is not None else _common.get_changed_files(root)
    in_push = (_common.push_context_base(root) if push_base is _UNSET else push_base) is not None
    errors: list[str] = []
    proofs = [p for p in changed_files if p.startswith(_proof_dir())]
    off = [p for p in proofs if proof_file.slug_of(p) is None]
    errors += [f"{p}: off the proof path grammar docs/plans/proof/<slug>.yaml" for p in off]
    errors += [f"{p}: a proof file is never deleted or renamed" for p in _deleted(root, diff_base, _proof_dir())]
    slugs = {s for s in map(proof_file.slug_of, proofs) if s}
    for plan_path in _common.plan_paths_from_changed(changed_files):
        slug = Path(plan_path).stem.removeprefix("PLAN-")
        before, now = _plan_ref(root, diff_base, slug), _plan_disk(root, slug)
        if before is not None and _gated_declared_at(root, diff_base, slug) and now is not None:
            errors += [f"{plan_path}: {m}" for m in pmp.gated_set_change(before, now)]
            if (root / proof_file.proof_rel(slug)).exists():
                slugs.add(slug)
    errors += _circular_errors(root, changed_files, diff_base)
    for deleted in _deleted(root, diff_base, _plans()):
        slug = Path(deleted).stem.removeprefix("PLAN-")
        if deleted.startswith(f"{_plans()}PLAN-") and _gated_declared_at(root, diff_base, slug):
            errors.append(f"{deleted}: a declared proof-gated plan is never deleted")
    shapes: list[re.Pattern[str]] = []
    ev: _Evidence | None = None
    if slugs:
        try:
            shapes = pmp.evidence_shapes(root)
            ev = _Evidence(
                prov.mode(in_push, os.environ.get("GITHUB_EVENT_NAME") == "pull_request"), proof_evidence.named_shapes(root)
            )
        except ValueError as exc:
            errors.append(str(exc))
    for slug in sorted(slugs):
        errors += _file_leg(slug, root, diff_base, in_push, shapes, ev) if shapes else []
    if not in_push and proofs:
        if len(slugs & {s for s in map(proof_file.slug_of, proofs) if s}) > 1:
            errors.append("a proof PR carries one plan's proof file")
        else:
            for slug in sorted({s for s in map(proof_file.slug_of, proofs) if s}):
                errors += _pull_request_legs(slug, root, diff_base, changed_files)
    count = 0
    if any(p in (_roadmap(),) or p.startswith(_plans()) for p in changed_files):
        done_errors, count = _done_invariant(root, diff_base)
        errors += done_errors
    for error in errors:
        print(f"  FAIL: {error}")
    failed.extend(errors)
    if not errors:
        print(f"  PASS: {len(slugs)} proof file(s) and {count} gated plan(s) examined.")
    registry.examined(len(slugs) + count, unit="proof files and gated plans")
# timing trial, never merged
