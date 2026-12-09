"""Plain data shapes and the pure judgement of one pair against the registration (file and line, or an anchor target)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from scripts.personas.dual_run.registration import Row

LANE_REFERENCE = "in_session"
LANE_CANDIDATE = "actions"


@dataclass(frozen=True)
class Finding:
    file: str
    line: int | None
    severity: str | None
    finding_id: str | None = None
    kind: str = "finding"
    anchor: str | None = None


@dataclass(frozen=True)
class Review:
    """One lane's verdict on one head: a run_ref's verdict row and its findings."""

    run_ref: str
    verdict: str | None
    findings: tuple[Finding, ...]
    parsed: bool
    dirty: bool | None = None
    definition_sha256: str | None = None
    served_model: str | None = None
    run_outcome: str = "verdict"
    valid_verdicts: tuple[str, ...] = ("PROCEED", "REVISE")
    cites: tuple[str, ...] = ()
    source_event_id: str | None = None

    @property
    def usable(self) -> bool:
        return self.parsed and self.verdict in self.valid_verdicts and self.run_outcome == "verdict"


@dataclass
class HeadFacts:
    """Everything the pairing reads about one head of a PR."""

    sha: str
    committed_at: float
    in_session: list[Review] = field(default_factory=list)
    actions: list[Review] = field(default_factory=list)
    actions_created_at: float | None = None
    runs: list[dict[str, Any]] = field(default_factory=list)
    ci_runs: list[dict[str, Any]] = field(default_factory=list)
    update_branch: bool = False
    is_tip: bool = False
    subject_key: str | None = None
    skip_reason: str | None = None
    carried_from: str | None = None
    base_sha: str | None = None
    plan_cites: tuple[str, ...] | None = ()


@dataclass
class PrFacts:
    number: int
    branch: str
    state: str
    merged_at: float | None
    closed_at: float | None
    changed_paths: tuple[str, ...]
    heads: list[HeadFacts]
    final_plan_text: str | None = None


@dataclass
class HeadResult:
    head_sha: str
    actions_run_ref: str | None
    in_session_run_ref: str | None
    outcome: str
    skip_reason: str | None = None
    created_at: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    subject_key: str | None = None


@dataclass(frozen=True)
class Judgement:
    outcome: str
    unmatched_in_session: tuple[Finding, ...] = ()
    unmatched_actions: tuple[Finding, ...] = ()
    under_graded: tuple[Finding, ...] = ()
    missed_tracked: tuple[Finding, ...] = ()


_DEC = re.compile(r"^(?:dec:|Decision\s+)(\d+)\b")


def decision_anchor(finding: Finding) -> str | None:
    """The target a scout finding names: dec:N, NS.n, mission or roadmap:<item> (contradictions, spirit and roadmap rows)."""
    anchor = (finding.anchor or "").strip()
    if not anchor:
        return None
    if finding.kind == "roadmap":
        return f"roadmap:{anchor}"
    found = _DEC.match(anchor)
    return f"dec:{found.group(1)}" if found else anchor


def plan_row(finding: Finding) -> str | None:
    """A plan critic anchor cut at its first ']' (inclusive), so a row and its field are one target."""
    anchor = (finding.anchor or "").strip()
    if not anchor:
        return None
    cut = anchor.find("]")
    return anchor[: cut + 1] if cut >= 0 else anchor


NORMALISERS: dict[str, Callable[[Finding], str | None]] = {"decision_anchor": decision_anchor, "plan_row": plan_row}


def in_set(finding: Finding, entries: list[str | dict[str, str]]) -> bool:
    """A bare entry matches on severity alone; a {kind, severity} pair matches that kind only."""
    for entry in entries:
        if isinstance(entry, dict):
            if entry.get("kind") == finding.kind and entry.get("severity") == finding.severity:
                return True
        elif entry == finding.severity:
            return True
    return False


def matches(a: Finding, b: Finding, row: Row) -> bool:
    if row.match_rule.get("kind", "file_line") == "anchor":
        norm = NORMALISERS[str(row.match_rule.get("normaliser"))]
        left, right = norm(a), norm(b)
        return left is not None and left == right
    if row.match_rule.get("same_file", True) and a.file != b.file:
        return False
    if a.line is None or b.line is None:
        return row.match_rule.get("file_level") == "same_file" and bool(a.file) and a.file == b.file
    return abs(a.line - b.line) <= int(row.match_rule.get("line_tolerance", 5))


def _blocking(review: Review, row: Row) -> list[Finding]:
    return [f for f in review.findings if in_set(f, row.blocking_severities)]


def judge(in_session: Review, actions: Review, row: Row) -> Judgement:
    """agree, break or divergent_high plus each lane's unmatched blocking findings and any under-graded match."""
    ref_block = _blocking(in_session, row)
    cand_block = _blocking(actions, row)
    unmatched_ref = tuple(f for f in ref_block if not any(matches(f, c, row) for c in cand_block))
    unmatched_cand = tuple(f for f in cand_block if not any(matches(f, r, row) for r in ref_block))
    graded_low = tuple(
        f for f in unmatched_ref if any(in_set(c, row.nit_severities) and matches(f, c, row) for c in actions.findings)
    )
    missed = tuple(
        f
        for f in in_session.findings
        if in_set(f, row.tracked_severities) and not any(matches(f, c, row) for c in actions.findings)
    )
    ref_blocks = in_session.verdict in row.verdicts.blocking
    cand_blocks = actions.verdict in row.verdicts.blocking
    if ref_blocks and not cand_blocks:
        return Judgement("break", unmatched_ref, unmatched_cand, graded_low, missed)
    if ref_blocks and cand_blocks and unmatched_ref:
        return Judgement("divergent_high", unmatched_ref, unmatched_cand, graded_low, missed)
    return Judgement("agree", unmatched_ref, unmatched_cand, graded_low, missed)
