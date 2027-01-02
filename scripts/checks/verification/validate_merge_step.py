"""Merge-step check (docs/contracts/git-ops.yaml approved_text_binding, resolves_trailer TRANSPORT).

For every plan whose implementation_declared flips in this diff:
  (T) outside push context, when the plan bundles recs and the declaration is COMMITTED, the union of
      the Resolves trailers over the branch commits (base..HEAD) must equal the bundled set exactly --
      a trailer only in the PR body never reaches the squash commit. A declaration present only in the
      working tree prints PENDING (the Commit Flow's --pre runs before the commit). A trailer-free closure-only
      branch (late_closure_route resolves the plan's implementation merge X) prints LATE-CLOSURE and is satisfied.
  (A) the approved-text sidecar docs/plans/approved/<slug>.yaml is read AT THE BASE: a build may not add,
      edit or delete it, and when present every bound file must carry exactly the approved words, and the base
      sidecar needs provenance (the operator's GitHub approval, or grandfathered; rec-4769): MISSING or UNVERIFIED
      fails in pull-request CI, is advisory elsewhere, and is skipped on a push. A bound file the branch leaves
      unchanged passes when exactly one earlier commit applied its words (approved_text.verify_landed; LANDED).
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from scripts import github_repository
from scripts.checks import _common, registry
from scripts.checks.verification import _implementation_merge, post_merge_proof, proof_file
from scripts.history_scrub import commit_map
from scripts.rec_trailer import parse_resolves_trailer
from scripts.roadmap import approved_text, approved_text_github, review_page
from scripts.roadmap import approved_text_provenance as provenance

_REMEDY_ADD = "add a commit whose message carries: Resolves: {ids}"
_REMEDY_REWRITE = (
    "rewrite the trailer-carrying commit's message (`git commit --amend` when it is the last commit, else "
    "`git reset --soft <merge-base>` and recommit with the corrected trailer) and push with --force-with-lease"
)
_UNSET: Any = object()
_PLAN_PREFIX = "PLAN-"


def trailer_remedy(expected: list[str], found: list[str]) -> list[str]:
    """One remedy per failing arm: a missing rec, an extra rec (shared with merge_step premerge)."""
    remedies = []
    if set(expected) - set(found):
        remedies.append(_REMEDY_ADD.format(ids=", ".join(expected)))
    if set(found) - set(expected):
        remedies.append(_REMEDY_REWRITE)
    return remedies


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _committed_trailer_union(root: Path, base: str) -> list[str]:
    log = _git(root, "log", "--format=%B%x00", f"{base}..HEAD").stdout
    found: list[str] = []
    for message in log.split("\0"):
        for rec_id in parse_resolves_trailer(message):
            if rec_id not in found:
                found.append(rec_id)
    return found


def _declared_at_head(plan_rel: str, root: Path) -> bool:
    return _common._plan_declared_at_ref(plan_rel, root, "HEAD")


def _check_trailer(plan_rel: str, bundled: list[str], root: Path, base: str) -> str | None:
    if not _declared_at_head(plan_rel, root):
        print(f"  PENDING trailer: declaration not committed ({plan_rel})")
        return None
    found = _committed_trailer_union(root, base)
    if set(found) == set(bundled):
        return None
    if not found:
        try:
            merge = _implementation_merge.late_closure_route(plan_rel, root, base, "HEAD")
        except _implementation_merge.LateClosureError as exc:
            return f"{plan_rel}: late closure: {exc}"
        if merge is not None:
            print(f"  LATE-CLOSURE {plan_rel}: bundled recs {bundled} closed by implementation merge {merge.sha}")
            return None
    remedies = "; ".join(trailer_remedy(bundled, found))
    return f"{plan_rel}: branch-commit Resolves trailers {found} != bundled_recommendations {bundled}; {remedies}"


def _closure_only_gated(plan_rel: str, data: dict[str, Any], root: Path, base: str) -> str | None:
    """A proof-gated plan declares in the PR that carries its code (post-merge-proof.yaml); a flip with no other
    scope file changed is refused."""
    scope = {s["file"] for s in data.get("scope") or [] if isinstance(s, dict) and isinstance(s.get("file"), str)}
    changed = set(_git(root, "diff", "--name-only", base, "HEAD").stdout.split())
    if changed & (scope - {plan_rel}):
        return None
    return f"{plan_rel}: closure-only flip of a proof-gated plan refused; it declares in the PR that carries its code"


@dataclass
class _Notes:
    info: list[str] = field(default_factory=list)
    advisory: list[str] = field(default_factory=list)


def _sidecar_provenance(
    slug: str, sidecar: approved_text.Sidecar, root: Path, in_push: bool, deadline: provenance.Deadline
) -> tuple[provenance.Verdict | None, str, str | None]:
    """The core over the base sidecar with the GitHub lookup: (verdict, mode, info); verdict None when skipped."""
    translate = commit_map.translator(root)
    return approved_text_github.resolve(
        slug, sidecar, root, in_push, deadline, informational=True, repo=github_repository.find(), translate=translate
    )


def _head_sha(root: Path) -> str:
    path = os.environ.get("GITHUB_EVENT_PATH")
    if path:
        try:
            sha = json.loads(Path(path).read_text(encoding="utf-8"))["pull_request"]["head"]["sha"]
            if isinstance(sha, str) and sha:
                return sha
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return _git(root, "rev-parse", "HEAD").stdout.strip() or "HEAD"


def _remedy(slug: str, sidecar: approved_text.Sidecar, root: Path) -> str:
    approved = approved_text.approved_digest(sidecar)
    return (
        f"dispatch approved-text-approval.yml from main with slug={slug} sha={_head_sha(root)} digest={approved} "
        f"fingerprint={review_page.fingerprint(approved)} and have the operator approve it on the run page "
        "(git-ops.yaml approved_text_binding); dispatch at the PR's final head, and if the head moves before the tap, "
        "re-run pr-validate after it (the approval stands while the sidecar is unchanged)"
    )


def _provenance_leg(
    slug: str, sidecar: approved_text.Sidecar, root: Path, in_push: bool, deadline: provenance.Deadline, notes: _Notes
) -> list[str]:
    rel = approved_text.sidecar_rel(slug)
    verdict, mode, info = _sidecar_provenance(slug, sidecar, root, in_push, deadline)
    if info:
        notes.info.append(info)
    if verdict is None:
        notes.info.append("SKIP: approval lookup (on main)")
        return []
    if verdict.kind not in (provenance.MISSING, provenance.UNVERIFIED):
        return []
    if provenance.is_failure(verdict, mode):
        return [f"{rel}: approval {verdict.kind} ({verdict.detail}); {_remedy(slug, sidecar, root)}"]
    notes.advisory.append(f"{verdict.kind} (advisory): {rel} ({verdict.detail})")
    return []


def _check_sidecar(slug: str, root: Path, base: str, in_push: bool, deadline: provenance.Deadline, notes: _Notes) -> list[str]:
    state = approved_text.sidecar_state(slug, root, base)
    if state in ("added", "changed", "deleted"):
        rel = approved_text.sidecar_rel(slug)
        return [f"{rel}: sidecar {state} on the branch; an approval is read at the base, never edited by its own build"]
    if state == "absent":
        return []
    try:
        sidecar = approved_text.load_sidecar_at(base, slug, root)
    except approved_text.ApprovedTextError as exc:
        return [f"{approved_text.sidecar_rel(slug)}: {exc}"]
    if not sidecar:
        return []
    failures, landed = approved_text.verify_landed(sidecar, slug, root, base)
    notes.info.extend(f"LANDED {rel} at {sha}" for rel, sha in landed.items())
    return failures or _provenance_leg(slug, sidecar, root, in_push, deadline, notes)


@registry.register("validate_merge_step", owner="platform")
def validate_merge_step(
    failed: list[str],
    root: Path | None = None,
    base: str | None = None,
    changed: list[str] | None = None,
    push_base: Any = _UNSET,
) -> None:
    """Fail a declared plan whose committed trailer or approved text breaks the merge-step contract.
    `root`, `base`, `changed` and `push_base` are fixture seams; real dispatch derives all four."""
    print("\n=== Merge-step validation ===")
    root = root if root is not None else _common.ROOT
    diff_base = base or _common.status_diff_base(root) or "origin/main"
    changed_files = changed if changed is not None else _common.get_changed_files(root)
    in_push = (_common.push_context_base(root) if push_base is _UNSET else push_base) is not None
    plans = _common.resolve_declared_plans(changed_files, root, diff_base)
    errors: list[str] = []
    notes = _Notes()
    deadline = provenance.Deadline(provenance.DEADLINE_SECONDS)
    for plan_rel in plans:
        data = yaml.safe_load((root / plan_rel).read_text(encoding="utf-8")) or {}
        bundled = post_merge_proof.expected_trailer(data, None, None)
        gated = proof_file.is_proof_gated(data)
        if not in_push and gated and _declared_at_head(plan_rel, root):
            closure = _closure_only_gated(plan_rel, data, root, diff_base)
            if closure:
                errors.append(closure)
        if not in_push and (bundled or gated):
            error = _check_trailer(plan_rel, bundled, root, diff_base)
            if error:
                errors.append(error)
        slug = Path(plan_rel).stem.removeprefix(_PLAN_PREFIX)
        errors.extend(
            f"{plan_rel}: approved text: {m}" for m in _check_sidecar(slug, root, diff_base, in_push, deadline, notes)
        )
    for line in notes.info:
        print(f"  {line}")
    for line in notes.advisory:
        print(f"  {line}")
    for error in errors:
        print(f"  FAIL: {error}")
    failed.extend(errors)
    if not errors and not notes.advisory:
        print(f"  PASS: {len(plans)} declared plan(s) examined.")
    registry.examined(len(plans), unit="plans")
