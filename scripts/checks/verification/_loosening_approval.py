"""Amendment-sidecar cite resolver and the one approval seam for plan-step-loosened candidates (rec-6252).

A plan amendment that loosens a carried verification step clears only by planned-change citing an amendment sidecar,
docs/plans/approved/<slug>.yaml, that the diff adds, that names the amended plan and the step, whose after words
landed in the head plan, and whose GitHub approval run exists (Decision 235 cl.1). read_approval is the only GitHub
approval call here; rec-6262 registers the approval port this seam becomes the first caller of.
"""

from __future__ import annotations

import re
import subprocess
import weakref
from pathlib import Path

from scripts import github_repository
from scripts.checks._common import PLAN_PATH_RE
from scripts.history_scrub import commit_map
from scripts.roadmap import approved_text_github, approved_words, review_page
from scripts.roadmap import approved_text_provenance as prov

_CITE_RE = re.compile(r"^docs/plans/approved/(?P<slug>[a-z0-9-]+)\.yaml$")
_STEP_SLUG_RE = re.compile(r"-step-(?P<steps>\d+(?:-\d+)*)$")
_NODE_RE = re.compile(r"^step-(?P<step>\d+)$")

_memo: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _read_at(root: Path, head: str | None, rel: str) -> str | None:
    if head is None:
        try:
            return (root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
    result = subprocess.run(
        ["git", "show", f"{head}:{rel}"], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False
    )
    return result.stdout if result.returncode == 0 else None


def read_approval(
    slug: str,
    sidecar: approved_words.Sidecar,
    root: Path,
    in_push: bool,
    deadline: prov.Deadline,
) -> tuple[prov.Verdict | None, str]:
    """(verdict, mode) for the amendment sidecar; verdict None when the lookup is skipped. One lookup per slug per run."""
    cache = _memo.setdefault(deadline, {})
    if slug not in cache:
        verdict, mode, _ = approved_text_github.resolve(
            slug,
            sidecar,
            root,
            in_push,
            deadline,
            informational=False,
            repo=github_repository.find(),
            translate=commit_map.translator(root),
        )
        cache[slug] = (verdict, mode)
    return cache[slug]


def _quotes_step(before: str, step: str) -> bool:
    pattern = rf"^\s*(?:-\s*)?\{{?\s*step:\s*[\"']?{re.escape(step)}[\"']?(?=[\s,}}]|$)"
    return re.search(pattern, before, re.M) is not None


def _dispatch_inputs(slug: str, sidecar: approved_words.Sidecar, root: Path, head: str | None) -> str:
    approved = approved_words.approved_digest(sidecar)
    sha = subprocess.run(
        ["git", "rev-parse", head or "HEAD"], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False
    ).stdout.strip()
    return (
        f"dispatch approved-text-approval.yml from main with slug={slug} sha={sha} digest={approved} "
        f"fingerprint={review_page.fingerprint(approved)} and have the operator approve the run"
    )


def _sidecar_refusal(sidecar: approved_words.Sidecar, plan_path: str, step: str, head_text: str | None) -> str | None:
    blocks = [b for b in sidecar.blocks if b.file == plan_path]
    if not blocks:
        return f"no block of the sidecar binds {plan_path}"
    if not any(_quotes_step(b.before, step) for b in blocks):
        return f"no block quotes step {step} of {plan_path}"
    head_words = approved_words.words(head_text or "")
    if not all(approved_words.find_all(head_words, approved_words.words(b.after)) for b in blocks):
        return f"a block's after words are not in the head {plan_path}"
    return None


def _cite_refusal(cite: str, candidate, added: set[str] | list[str]) -> tuple[str | None, str, str]:
    """(reason, slug, step); reason None when the cite's shape fits the candidate."""
    match = _CITE_RE.match(cite)
    if candidate.category != "plan-step-loosened":
        return "the cite form is for a plan-step-loosened candidate only", "", ""
    if match is None:
        return "the cite is not docs/plans/approved/<slug>.yaml", "", ""
    slug = match.group("slug")
    node = _NODE_RE.match(candidate.node)
    plan = PLAN_PATH_RE.match(candidate.path)
    if node is None or plan is None:
        return "no sidecar clears an unparseable plan; fix the plan YAML", slug, ""
    step = node.group("step")
    if slug == plan.group(1):
        return "the cite is the plan's own build sidecar, not an amendment sidecar", slug, step
    steps = _STEP_SLUG_RE.search(slug)
    if steps is None or step not in steps.group("steps").split("-"):
        return f"the sidecar slug does not end -step-<S> naming step {step}", slug, step
    if cite not in added:
        return "the sidecar is not added in this diff (an approval is spent once)", slug, step
    return None, slug, step


def loosening_cite_resolves(
    cite: str,
    candidate,
    root: Path,
    head: str | None,
    added: set[str] | list[str],
    in_push: bool,
    deadline: prov.Deadline,
) -> tuple[bool, str]:
    """(resolves, note). A refusal's note names why; an advisory or skipped lookup resolves with its own note."""
    reason, slug, step = _cite_refusal(cite, candidate, added)
    if reason is not None:
        return False, reason
    try:
        sidecar = approved_words.parse_sidecar(_read_at(root, head, cite) or "")
    except approved_words.ApprovedTextError as exc:
        return False, f"the sidecar does not parse: {exc}"
    refusal = _sidecar_refusal(sidecar, candidate.path, step, _read_at(root, head, candidate.path))
    if refusal is not None:
        return False, refusal
    verdict, mode = read_approval(slug, sidecar, root, in_push, deadline)
    if verdict is None:
        return True, "approval lookup skipped (push)"
    if verdict.kind in (prov.APPROVED, prov.GRANDFATHERED):
        return True, ""
    detail = f"approval {verdict.kind} ({verdict.detail})"
    if prov.is_failure(verdict, mode):
        extra = f"; {_dispatch_inputs(slug, sidecar, root, head)}" if verdict.kind == prov.MISSING else ""
        return False, f"{detail}{extra}"
    return True, f"ADVISORY: {detail}"
