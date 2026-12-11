"""Builds every pair of each code PR from the lanes' rows and the PR's runs; typed skips for heads that do not pair."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import yaml

from scripts.personas.dual_run import alignment
from scripts.personas.dual_run.judge import Finding, HeadFacts, HeadResult, PrFacts, Review, judge
from scripts.personas.dual_run.registration import REF, Git, Row, show
from src.persona_hosts.image_pin import PIN_PATH

AUDIT_PREFIX = "docs/audit-prompts/"
_REF = re.compile(r"litellm:gha:(\d+)/(\d+)")
FAILED = frozenset({"failure", "timed_out", "startup_failure"})


@dataclass(frozen=True)
class Context:
    row: Row
    branch_prefixes: tuple[str, ...]
    advisory_at: Callable[[float], str]


def _ref_key(review: Review) -> tuple[int, int]:
    found = _REF.match(review.run_ref or "")
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


def no_in_session_lane(pr: PrFacts, ctx: Context) -> bool:
    if not any(pr.branch.startswith(p) for p in ctx.branch_prefixes):
        return True
    if not pr.changed_paths:
        return False
    return all(p.startswith(AUDIT_PREFIX) for p in pr.changed_paths) or all(p == PIN_PATH for p in pr.changed_paths)


def require_clean(row: Row) -> bool:
    """A plan scout round projects subject_dirty None, so only the scout_fingerprint plan row skips the clean test."""
    return row.unit != "plan_pr" or row.subject_key == "plan_blob"


def _identity(review: Review) -> tuple[str | None, str | None]:
    return (review.definition_sha256, review.served_model)


def original_rounds(head: HeadFacts, *, require_clean: bool = True) -> tuple[list[Review], int]:
    """(the head's original round and the repeats sharing its definition and served model, the dropped count).

    Clean rows are ordered by final-text event id (an untimed row after every timed one, run_ref breaking ties); the
    first usable one is the original round and is always kept. A row whose (definition_sha256, served_model) pair
    differs from the original's is dropped, so a calibration repeat on another model or definition never reads as a
    changed head. With no usable clean row every clean row is kept.
    """
    clean = [r for r in head.in_session if r.dirty is False or not require_clean]
    ordered = sorted(clean, key=lambda r: (r.source_event_id is None, r.source_event_id or "", r.run_ref))
    anchor = next((r for r in ordered if r.usable), None)
    if anchor is None:
        return ordered, 0
    kept = [r for r in ordered if r is anchor or _identity(r) == _identity(anchor)]
    return kept, len(ordered) - len(kept)


def in_session_side(head: HeadFacts, *, require_clean: bool = True) -> tuple[Review | None, str | None]:
    """(the head's original in-session review, else a skip reason: no_pair, in_session_failure or unstable).

    A plan scout result projects subject_dirty None (the round judges a plan, not a worktree), so unit plan_pr passes
    require_clean False. The in-session lane keeps the original round (repeats measure variance); the Actions lane
    takes the latest run because a later run replaces a failed one.
    """
    kept, _ = original_rounds(head, require_clean=require_clean)
    if not kept:
        return None, "no_pair"
    usable = [r for r in kept if r.usable]
    if not usable:
        return None, "in_session_failure"
    if len({r.verdict for r in usable}) > 1:
        return None, "unstable"
    return usable[0], None


def actions_review(head: HeadFacts) -> Review | None:
    """The latest usable Actions review of the head; a failed run is replaced by a later run_ref when one exists."""
    usable = sorted((r for r in head.actions if r.usable), key=_ref_key)
    return usable[-1] if usable else None


def _ended(pr: PrFacts) -> float | None:
    times = [t for t in (pr.merged_at, pr.closed_at) if t is not None]
    return min(times) if times else None


def _concluded(run: dict[str, Any]) -> float:
    return float(run.get("updated_at") or run.get("created_at") or 0)


def actions_loss(pr: PrFacts, head: HeadFacts) -> str:
    """The typed reason a head has no usable Actions verdict."""
    if any(not r.usable for r in head.actions):
        return "actions_failure"
    ci_done = max((_concluded(r) for r in head.ci_runs), default=None)
    upstream = [r for r in head.runs if ci_done is not None and float(r.get("created_at") or 0) >= ci_done]
    next_push = None if head.is_tip else _next_push_time(pr, head)
    times = [_concluded(r) for r in [*head.ci_runs, *upstream]]
    superseded = next_push is not None and (not times or any(t >= next_push for t in times))
    if any(r.get("conclusion") == "cancelled" for r in [*head.ci_runs, *head.runs]) or superseded:
        return "cancelled_by_push"
    ended = _ended(pr)
    latest = max((_concluded(r) for r in head.runs), default=None)
    if ended is not None and (latest is None or ended < latest):
        return "pr_closed_before_verdict"
    if any(r.get("conclusion") in FAILED for r in [*head.runs, *head.ci_runs]):
        return "actions_failure"
    return "not_routed"


def _push_time(head: HeadFacts) -> float:
    """When the head reached GitHub: its earliest ci.yml run, else its earliest persona-verdict run, else its commit.

    The persona-run fallback is an upper bound (late by at most the trigger-run latency, so it can only under-type
    cancelled_by_push); the commit-time fallback is a lower bound (it can only over-type it). A None created_at is skipped.
    """
    for runs in (head.ci_runs, head.runs):
        created = [float(r["created_at"]) for r in runs if r.get("created_at") is not None]
        if created:
            return min(created)
    return head.committed_at


def _next_push_time(pr: PrFacts, head: HeadFacts) -> float | None:
    later = [_push_time(h) for h in pr.heads if h.committed_at > head.committed_at]
    return min(later) if later else None


def _verdicts_differ(reviews: list[Review]) -> bool:
    return len({r.verdict for r in reviews if r.usable}) > 1


def _subject(finding: Finding) -> str:
    return finding.finding_id or f"{finding.file}:{finding.line}"


def _after_series_proceed(pr: PrFacts, head: HeadFacts, ctx: Context) -> bool:
    """True when an earlier head of the PR has a clean usable in-session review whose verdict is clear (the series' end)."""
    clear = ctx.row.verdicts.clear
    for other in pr.heads:
        if other.committed_at >= head.committed_at:
            continue
        review, _ = in_session_side(other, require_clean=require_clean(ctx.row))
        if review is not None and review.verdict in clear:
            return True
    return False


def pair_head(pr: PrFacts, head: HeadFacts, ctx: Context) -> HeadResult:
    created = head.actions_created_at if head.actions_created_at is not None else head.committed_at
    base = HeadResult(head.sha, None, None, "skipped", created_at=created, subject_key=head.subject_key)
    if head.update_branch:
        base.skip_reason = "update_branch"
        return base
    if head.skip_reason is not None:
        base.skip_reason = head.skip_reason
        if head.carried_from:
            base.detail["carried_from"] = head.carried_from
        return base
    plan_unit = ctx.row.unit == "plan_pr"
    ref, ref_reason = in_session_side(head, require_clean=require_clean(ctx.row))
    blocking = ctx.row.verdicts.blocking
    cand = actions_review(head)
    base.in_session_run_ref = ref.run_ref if ref else None
    base.actions_run_ref = cand.run_ref if cand else None
    kept, dropped = original_rounds(head, require_clean=require_clean(ctx.row))
    base.detail["variance_changed"] = _verdicts_differ(head.actions) or _verdicts_differ(kept)
    base.detail["repeats"] = len([r for r in head.actions if r.usable]) > 1 or len(kept) > 1
    if dropped:
        base.detail["in_session_dropped"] = dropped
    if cand is not None:
        base.detail.update(actions_definition_sha256=cand.definition_sha256, actions_served_model=cand.served_model)
    if ref is not None:
        base.detail.update(in_session_definition_sha256=ref.definition_sha256, in_session_served_model=ref.served_model)
    if cand is None:
        base.detail["in_session_revise"] = ref is not None and ref.verdict in blocking
        base.skip_reason = "advisory_disabled" if ctx.advisory_at(created) != "enabled" else actions_loss(pr, head)
        return base
    if ref is None:
        if ref_reason == "no_pair" and ctx.row.post_series_heads == "skip" and _after_series_proceed(pr, head, ctx):
            base.skip_reason = "post_series"
            return base
        base.skip_reason = ref_reason
        if ref_reason == "unstable":
            base.detail["disagreements"] = [("unstable", "verdict")]
        return base
    result = judge(ref, cand, ctx.row)
    base.outcome = result.outcome
    subjects: list[tuple[str, str]] = []
    if result.outcome in ("break", "divergent_high"):
        subjects.append((result.outcome, "verdict"))
    subjects += [("under_graded", _subject(f)) for f in result.under_graded]
    subjects += [("actions_only_high", _subject(f)) for f in result.unmatched_actions]
    subjects += [("missed_tracked", _subject(f)) for f in result.missed_tracked]
    base.detail["disagreements"] = subjects
    base.detail.update(
        {
            "unmatched_in_session": len(result.unmatched_in_session),
            "unmatched_actions": len(result.unmatched_actions),
            "under_graded": len(result.under_graded),
            "actions_only_revise": cand.verdict in blocking and ref.verdict not in blocking,
            "in_session_revise": ref.verdict in blocking,
        }
    )
    if plan_unit:
        base.detail["missed_tracked"] = len(result.missed_tracked)
        base.detail["cite_difference"] = sorted(set(ref.cites) ^ set(cand.cites))
        if ctx.row.alignment_severities:
            base.detail["alignment"] = alignment.judge_alignment(ref, cand, ctx.row, head.plan_cites, pr.final_plan_text)
    return base


def pair_pr(pr: PrFacts, ctx: Context) -> list[HeadResult]:
    if no_in_session_lane(pr, ctx):
        return [
            HeadResult(h.sha, None, None, "skipped", "no_in_session_lane", h.actions_created_at or h.committed_at)
            for h in pr.heads
        ]
    heads = sorted(pr.heads, key=lambda h: h.committed_at)
    if ctx.row.subject_key != "head":
        _inherit_in_session(heads)
    return [pair_head(pr, h, ctx) for h in heads]


def _inherit_in_session(heads: list[HeadFacts]) -> None:
    """Heads of one PR that share a subject key are one judged input: a head without a round reads its sibling's."""
    rounds: dict[str, list[Review]] = {}
    for h in heads:
        if h.subject_key and h.in_session:
            rounds.setdefault(h.subject_key, h.in_session)
    for h in heads:
        if h.subject_key and not h.in_session and h.subject_key in rounds:
            h.in_session = rounds[h.subject_key]


CONFIG = "docs/contracts/project-configuration.yaml"
GIT_OPS = "docs/contracts/git-ops.yaml"


def yaml_dict(text: str | None) -> dict[str, Any]:
    try:
        doc = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        return {}
    return doc if isinstance(doc, dict) else {}


def advisory_from_text(text: str | None, persona: str) -> str:
    """enabled, disabled or bad: gates.<persona>.advisory_runs, read by the rule scripts.personas.route.advisory_state uses."""
    settings = yaml_dict(text).get("settings")
    if not isinstance(settings, list):
        return "bad"
    rows = [r for r in settings if isinstance(r, dict) and r.get("id") == f"gates.{persona}.advisory_runs"]
    if not rows:
        return "enabled"
    if len(rows) > 1:
        return "bad"
    defaults = rows[0].get("defaults")
    local = defaults.get("local") if isinstance(defaults, dict) else None
    cloud = defaults.get("cloud") if isinstance(defaults, dict) else None
    if local != cloud or type(local) is not str or local not in ("enabled", "disabled"):
        return "bad"
    return local


def advisory_reader(git: Git, persona: str):  # type: ignore[no-untyped-def]
    """advisory_at(epoch): the state at the main commit current when a run was created (cached per commit)."""
    cache: dict[str, str] = {}

    def at(epoch: float) -> str:
        sha = (git("log", "-1", "--format=%H", f"--until={int(epoch)}", REF, "--", CONFIG) or "").strip()
        if not sha:
            return "enabled"
        if sha not in cache:
            cache[sha] = advisory_from_text(show(git, sha, CONFIG), persona)
        return cache[sha]

    return at


def branch_prefixes(git: Git) -> tuple[str, ...]:
    doc = yaml_dict(show(git, REF, GIT_OPS))
    value = (
        (doc.get("branching_topology") or {}).get("agent_branch_prefixes")
        if isinstance(doc.get("branching_topology"), dict)
        else None
    )
    return tuple(p for p in value if isinstance(p, str)) if isinstance(value, list) else ()
