"""Pure judgement of one pair against the registration (same file, line within the tolerance)."""

from __future__ import annotations

from dataclasses import dataclass

from scripts.personas.dual_run.model import Finding, Review
from scripts.personas.dual_run.registration import Row


@dataclass(frozen=True)
class Judgement:
    outcome: str
    unmatched_in_session: tuple[Finding, ...] = ()
    unmatched_actions: tuple[Finding, ...] = ()
    under_graded: tuple[Finding, ...] = ()


def matches(a: Finding, b: Finding, row: Row) -> bool:
    if row.match_rule.get("same_file", True) and a.file != b.file:
        return False
    if a.line is None or b.line is None:
        return False
    return abs(a.line - b.line) <= int(row.match_rule.get("line_tolerance", 5))


def _blocking(review: Review, row: Row) -> list[Finding]:
    return [f for f in review.findings if f.severity in row.blocking_severities]


def judge(in_session: Review, actions: Review, row: Row) -> Judgement:
    """agree, break or divergent_high plus each lane's unmatched blocking findings and any under-graded match."""
    ref_block = _blocking(in_session, row)
    cand_block = _blocking(actions, row)
    unmatched_ref = tuple(f for f in ref_block if not any(matches(f, c, row) for c in cand_block))
    unmatched_cand = tuple(f for f in cand_block if not any(matches(f, r, row) for r in ref_block))
    graded_low = tuple(
        f for f in unmatched_ref if any(c.severity in row.nit_severities and matches(f, c, row) for c in actions.findings)
    )
    if in_session.verdict == "REVISE" and actions.verdict == "PROCEED":
        return Judgement("break", unmatched_ref, unmatched_cand, graded_low)
    if in_session.verdict == "REVISE" and actions.verdict == "REVISE" and unmatched_ref:
        return Judgement("divergent_high", unmatched_ref, unmatched_cand, graded_low)
    return Judgement("agree", unmatched_ref, unmatched_cand, graded_low)
