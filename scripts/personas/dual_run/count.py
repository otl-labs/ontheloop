"""Pure count over judged PRs (not pairs): marks, streak, resets, ceilings, window validity, variance."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from scripts.llm import tier_selection
from scripts.personas.dual_run import alignment, registration
from scripts.personas.dual_run.judge import HeadResult
from scripts.personas.dual_run.pairing import CONFIG, yaml_dict
from scripts.personas.dual_run.registration import Row, commits, show, tree_hash

UNPAIRED = ("no_pair", "in_session_failure")
NO_VERDICT = ("actions_failure", "cancelled_by_push", "pr_closed_before_verdict")
PAIR_FIELDS = (
    "actions_definition_sha256",
    "actions_served_model",
    "in_session_definition_sha256",
    "in_session_served_model",
)


@dataclass
class PrOutcome:
    change_id: str
    state: str
    ended_at: float | None
    heads: list[HeadResult]
    lane_absent: bool = False
    seed: bool = False
    mark: str = "uncounted"
    skip_reason: str | None = None
    uncounted_reason: str | None = None
    segment: int = 0


@dataclass
class Reads:
    prs: list[PrOutcome]
    streak: int
    validity: dict[str, Any]
    ceilings: dict[str, Any]
    unjudged_revise_heads: list[dict[str, Any]]
    unjudged_revise_share: float | None
    actions_only_revise_share: float | None
    variance: dict[str, Any]
    boundaries: list[float] = field(default_factory=list)
    alignment: dict[str, Any] | None = None


def _paired(h: HeadResult) -> bool:
    return h.skip_reason is None and h.outcome in ("agree", "break", "divergent_high")


def n_rule_inputs(prs: list[PrOutcome]) -> dict[str, Any]:
    """The N rule's inputs over the window's closed PRs: those with a paired head (b) and those whose paired head's
    in-session verdict is blocking (a)."""
    paired = [p for p in prs if p.state != "open" and any(_paired(h) for h in p.heads)]
    revise = [p for p in paired if any(_paired(h) and h.detail.get("in_session_revise") for h in p.heads)]
    return {
        "revise_prs": len(revise),
        "paired_prs": len(paired),
        "revise_pr_ids": [p.change_id for p in revise],
        "paired_pr_ids": [p.change_id for p in paired],
    }


def pair_resets(heads: list[HeadResult], starts: float) -> list[float]:
    """Boundaries (the changed pair's own time) where a definition hash or served model differs from the previous pair."""
    out: list[float] = []
    prev: HeadResult | None = None
    for h in sorted((h for h in heads if _paired(h) and (h.created_at or 0) > starts), key=lambda h: h.created_at or 0):
        if prev is not None and any(h.detail.get(k) != prev.detail.get(k) for k in PAIR_FIELDS):
            out.append(h.created_at or 0)
        prev = h
    return out


def _segment(head: HeadResult, boundaries: list[float]) -> int:
    return sum(1 for b in boundaries if (head.created_at or 0) >= b)


def mark_pr(pr: PrOutcome, status: str, boundaries: list[float]) -> None:
    if pr.state == "open":
        pr.mark = "pending"
        return
    if status != "counting" or not boundaries:
        pr.mark = "uncounted"
        pr.uncounted_reason = "calibrating"
        return
    last = len(boundaries)
    paired = [h for h in pr.heads if _paired(h)]
    segs = [_segment(h, boundaries) for h in paired]
    if any(s == last and h.outcome == "break" for s, h in zip(segs, paired, strict=True)):
        pr.mark = "break"
        pr.segment = last
        return
    pr.mark = "uncounted"
    if paired and all(s == 0 for s in segs):
        pr.uncounted_reason = "before_counting_starts"
    elif any(s < last for s in segs):
        pr.uncounted_reason = "straddle"
    elif any(h.detail.get("in_session_revise") and not _paired(h) and h.skip_reason for h in pr.heads):
        pr.uncounted_reason = "unjudged_revise"
    elif paired and any(h.skip_reason == "no_pair" and h.actions_run_ref for h in pr.heads):
        pr.uncounted_reason = "unreviewed_head"
    elif not paired:
        pr.mark = "skipped"
        pr.skip_reason = next((h.skip_reason for h in pr.heads), None)
    else:
        pr.mark, pr.segment = "counted", last


def _share(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


NEUTRAL = (
    "carried",
    "stale_scout",
    "multi_plan",
    "update_branch",
    "post_series",
    "unstable",
    "advisory_disabled",
    "not_routed",
)


def _inputs(prs: list[PrOutcome]) -> list[tuple[PrOutcome, HeadResult]]:
    """One representative head per (PR, subject key): a paired head when the key has one, else its first head.

    A row whose subject key is the head gives every head its own input; carried and stale_scout heads sit in no input.
    """
    groups: dict[tuple[str, str], list[HeadResult]] = {}
    owners: dict[str, PrOutcome] = {}
    for p in prs:
        if p.lane_absent:
            continue
        owners[p.change_id] = p
        for h in p.heads:
            if h.skip_reason in NEUTRAL:
                continue
            groups.setdefault((p.change_id, h.subject_key or h.head_sha), []).append(h)
    out = []
    for (change_id, _key), heads in groups.items():
        chosen = next((h for h in heads if _paired(h)), heads[0])
        out.append((owners[change_id], chosen))
    return out


def _variance_inputs(prs: list[PrOutcome]) -> list[list[HeadResult]]:
    """One input per lane-present PR and subject key (else head sha), over every head of the group."""
    groups: dict[tuple[str, str], list[HeadResult]] = {}
    for p in prs:
        if p.lane_absent:
            continue
        for h in p.heads:
            groups.setdefault((p.change_id, h.subject_key or h.head_sha), []).append(h)
    return list(groups.values())


def count_window(
    prs: list[PrOutcome], row: Row, counting_starts: float | None, main_resets: list[float], until: float
) -> Reads:
    starts = counting_starts if counting_starts is not None else float("inf")
    heads = [h for p in prs for h in p.heads]
    boundaries: list[float] = []
    if counting_starts is not None:
        boundaries = sorted(
            [counting_starts + 0.001] + [r + 0.001 for r in main_resets if starts < r <= until] + pair_resets(heads, starts)
        )
    for pr in prs:
        mark_pr(pr, row.status, boundaries)
    scored = sorted((p for p in prs if p.mark in ("counted", "break")), key=lambda p: p.ended_at or 0)
    streak = 0
    for pr in scored:
        if pr.mark == "break":
            streak = 0
        else:
            streak += 1
    judged = _inputs(prs)
    in_window = [h for _p, h in judged]
    paired = [h for h in in_window if _paired(h)]
    unjudged = [
        {"change_id": p.change_id, "head_sha": h.head_sha, "cause": h.skip_reason}
        for p in prs
        for h in p.heads
        if h.detail.get("in_session_revise") and not _paired(h)
    ]
    revise_pairs = [(p, h) for p, h in judged if _paired(h) and h.detail.get("in_session_revise")]
    seed_n = sum(1 for p, _h in revise_pairs if p.seed)
    ceilings = {
        "unpaired_share": _share(sum(h.skip_reason in UNPAIRED for h in in_window), len(in_window)),
        "no_verdict_share": _share(sum(h.skip_reason in NO_VERDICT for h in in_window), len(in_window)),
        "divergent_high_share": _share(sum(h.outcome == "divergent_high" for h in paired), len(paired)),
    }
    if row.tracked_severities:
        ceilings["missed_tracked_share"] = _share(sum(bool(h.detail.get("missed_tracked")) for h in paired), len(paired))
    aligned = None
    if row.alignment_severities:
        aligned = alignment.window_alignment([h.detail.get("alignment") for h in paired])
        ceilings["missed_noted_share"] = aligned["missed_noted_share"]
    breached = [k for k, v in ceilings.items() if v is not None and v > row.ceilings.get(k, 1.0)]
    revise_n = len(revise_pairs)
    validity = {
        "valid": not breached and revise_n >= row.validity_min_in_session_revise,
        "breached_ceilings": breached,
        "in_session_revise_pairs": {"total": revise_n, "seed": seed_n, "non_seed": revise_n - seed_n},
        "min_in_session_revise": row.validity_min_in_session_revise,
    }
    var_inputs = _variance_inputs(prs)
    changed = sum(1 for g in var_inputs if any(h.detail.get("variance_changed") for h in g))
    variance = {
        "heads_with_repeats": sum(1 for g in var_inputs if any(h.detail.get("repeats") for h in g)),
        "heads_changed": changed,
        "in_session_dropped_heads": sum(1 for g in var_inputs if any(h.detail.get("in_session_dropped") for h in g)),
        "max_changed_heads": row.variance.get("max_changed_heads", 1),
        "untrusted": changed > row.variance.get("max_changed_heads", 1),
        "heads_wanted": row.variance.get("heads"),
    }
    return Reads(
        prs=prs,
        streak=streak,
        validity=validity,
        ceilings=ceilings,
        unjudged_revise_heads=unjudged,
        unjudged_revise_share=_share(len(unjudged), len(unjudged) + revise_n),
        actions_only_revise_share=_share(sum(bool(h.detail.get("actions_only_revise")) for h in paired), len(paired)),
        variance=variance,
        boundaries=boundaries,
        alignment=aligned,
    )


PROJECTION = "scripts/persona_contracts/findings.py"
IMAGE = "config/persona_image.yaml"
IMPLEMENT = ".claude/commands/implement.md"
JUDGE_DIR = "scripts/personas/dual_run"
FINDINGS_READ = "scripts/persona_contracts/findings_read.py"
INFERENCE = "docs/contracts/inference-provider.yaml"
PROJECT = "ontheloop/project.yaml"  # held to files.project_file by a test, so that an import reads no file
WATCHED = [CONFIG, INFERENCE, PROJECT, IMAGE, PROJECTION, IMPLEMENT, JUDGE_DIR, FINDINGS_READ, registration.PATH]
HEADING = "### Dual-run head review (T4.28 c5 trial)"
DEFAULT_PROTOCOL = [registration.Section(path=IMPLEMENT, heading=HEADING)]
_VERSION = re.compile(r"^PROJECTION_VERSION\s*=\s*(\d+)", re.M)


def subsection_sha(text: str | None, heading: str = HEADING) -> str | None:
    """sha256 of a subsection: its heading line up to the next markdown heading."""
    if not text or heading not in text:
        return None
    body = text.split(heading, 1)[1]
    end = re.search(r"^#", body, re.M)
    section = heading + (body[: end.start()] if end else body)
    return hashlib.sha256(section.encode("utf-8")).hexdigest()


def selection_at(git: registration.Git, rev: str, persona: str) -> str:
    """thinking/effort the persona primary resolves to at a commit; a raise is the typed value selection_error."""
    try:
        chosen = tier_selection.resolve(
            persona,
            "primary",
            inference_provider=tier_selection.join(
                yaml_dict(show(git, rev, INFERENCE)), tier_selection.choices_in(yaml_dict(show(git, rev, PROJECT)))
            ),
            project_configuration=yaml_dict(show(git, rev, CONFIG)),
        )
    except (tier_selection.TierSelectionError, KeyError, TypeError, ValueError, AttributeError):
        return "selection_error"
    return f"{chosen.thinking}/{chosen.effort}"


def watched_for(row: Row | None) -> list[str]:
    """The fixed sources plus the row's reference_protocol paths and watched_paths (order kept, no repeats)."""
    extra = [] if row is None else [*(s.path for s in row.reference_protocol), *row.watched_paths]
    return list(dict.fromkeys([*WATCHED, *extra]))


def fingerprint(git: registration.Git, rev: str, persona: str, row: Row | None = None) -> dict[str, Any]:
    projection = _VERSION.search(show(git, rev, PROJECTION) or "")
    protocol = (row.reference_protocol if row is not None and row.reference_protocol else None) or DEFAULT_PROTOCOL
    out: dict[str, Any] = {
        "selection": selection_at(git, rev, persona),
        "image_digest": yaml_dict(show(git, rev, IMAGE)).get("digest"),
        "projection_version": projection.group(1) if projection else None,
        "trial_subsection": [subsection_sha(show(git, rev, s.path), s.heading) for s in protocol],
        "judge_tree": tree_hash(git, rev, JUDGE_DIR),
        "findings_read": tree_hash(git, rev, FINDINGS_READ),
    }
    if row is not None and row.watched_paths:
        out["watched_paths"] = {p: tree_hash(git, rev, p) for p in row.watched_paths}
    return out


def row_extras(row: Row | None) -> bool:
    """True when the row adds reset sources beyond the fixed sources and the default implement.md trial subsection."""
    return row is not None and bool(row.watched_paths or row.reference_protocol != DEFAULT_PROTOCOL)


def main_resets(git: registration.Git, persona: str, row: Row | None = None) -> list[float]:
    """Epochs of main commits after which a watched source's fingerprint differs from the previous commit's."""
    out: list[float] = []
    prev: dict[str, Any] | None = None
    for sha, epoch in commits(git, watched_for(row)):
        now = fingerprint(git, sha, persona, row)
        if prev is not None and now != prev:
            out.append(float(epoch))
        prev = now
    return out
