"""Assembles the one JSON read-back object from gathered PRs, the registration, the records and the main-history resets."""

from __future__ import annotations

from typing import Any

from scripts.ci.push_scope import confined_to_plans
from scripts.personas.dual_run import count, gitio, pairing, records, registration
from scripts.personas.dual_run.model import PrFacts


def pair_window(prs: list[PrFacts], ctx: pairing.Context) -> list[count.PrOutcome]:
    out: list[count.PrOutcome] = []
    for pr in prs:
        if confined_to_plans(set(pr.changed_paths)):
            continue
        ended = pairing._ended(pr)
        state = "open" if pr.state == "open" else ("merged" if pr.merged_at else "closed")
        out.append(
            count.PrOutcome(
                str(pr.number), state, ended, pairing.pair_pr(pr, ctx), lane_absent=pairing.no_in_session_lane(pr, ctx)
            )
        )
    return out


def _disagreements(prs: list[count.PrOutcome]) -> list[dict[str, str]]:
    return [
        {"change_id": p.change_id, "head_sha": h.head_sha, "kind": kind, "subject": subject}
        for p in prs
        for h in p.heads
        for kind, subject in h.detail.get("disagreements", [])
    ]


def read_back(
    git: gitio.Git,
    reg: registration.Registration,
    prs: list[count.PrOutcome],
    *,
    window: dict[str, str],
    until: float,
    main_resets: list[float],
    judge_tree: str | None,
) -> dict[str, Any]:
    reads = count.count_window(prs, reg.row, reg.counting_starts, [*main_resets, *reg.row_reset_epochs], until)
    recs = records.load_records(git, reg.persona, until=until, epoch_time=reg.records_epoch_time)
    found = _disagreements(prs)
    undisposed = [d for d in found if records.record_name(d["head_sha"], d["subject"]) not in recs.names]
    validity = dict(reads.validity)
    if recs.tampered or recs.invalid:
        validity["valid"] = False
        validity["records_tampered"] = recs.tampered
        validity["records_invalid"] = recs.invalid
    return {
        "registration_sha256": reg.sha256,
        "judge_tree_sha": judge_tree,
        "persona": reg.persona,
        "status": reg.row.status,
        "n": reg.row.n,
        "window": window,
        "prs": [
            {
                "change_id": p.change_id,
                "mark": p.mark,
                "skip_reason": p.skip_reason,
                "uncounted_reason": p.uncounted_reason,
                "heads": [
                    {
                        "head_sha": h.head_sha,
                        "actions_run_ref": h.actions_run_ref,
                        "in_session_run_ref": h.in_session_run_ref,
                        "outcome": h.skip_reason or h.outcome,
                    }
                    for h in p.heads
                ],
            }
            for p in reads.prs
        ],
        "resets": reads.boundaries,
        "streak": reads.streak,
        "validity": validity,
        "ceilings": reads.ceilings,
        "unjudged_revise_heads": reads.unjudged_revise_heads,
        "unjudged_revise_share": reads.unjudged_revise_share,
        "actions_only_revise_share": reads.actions_only_revise_share,
        "variance": reads.variance,
        "divergent_high": [d for d in found if d["kind"] == "divergent_high"],
        "undisposed": undisposed,
    }
