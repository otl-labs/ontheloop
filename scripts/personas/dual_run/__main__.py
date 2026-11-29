"""CLI: python -m scripts.personas.dual_run --persona code_reviewer --day-from D --day-to D [--profile P].

Read-only. Prints one JSON object (see readback.read_back). Exit 0 on success, 1 on a typed error line naming a class
word only, never a body, token or value.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.ci.push_scope import confined_to_plans
from scripts.persona_contracts import findings_read
from scripts.persona_contracts.findings import FindingRow
from scripts.persona_contracts.findings_read import WORKFLOW, Get, ReadError, _paged
from scripts.personas import resolve_pr
from scripts.personas.dual_run import count, pairing, records, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review
from scripts.personas.dual_run.registration import REF, Git, GitError, RegistrationError, make_git, tree_hash

ROOT = Path(__file__).resolve().parents[3]


CI_WORKFLOW = "ci.yml"
UPDATE_BRANCH_MESSAGE = "Merge branch"


def epoch(stamp: Any) -> float | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def day_of(value: float) -> str:
    return datetime.fromtimestamp(value, UTC).date().isoformat()


def finding_of(row: FindingRow) -> Finding:
    parts = (row.anchor or "").rsplit(":", 2)
    file = parts[0] if len(parts) == 3 else (row.anchor or "")
    line = int(parts[1]) if len(parts) == 3 and parts[1].isdigit() else None
    return Finding(file, line, row.severity, row.finding_id)


def reviews_by_head(rows: list[FindingRow], agent_type: str, lane: str) -> dict[str, list[Review]]:
    """Reviews per subject head: one per run_ref, a verdict row plus its finding rows."""
    grouped: dict[tuple[str, str], list[FindingRow]] = defaultdict(list)
    for row in rows:
        if row.lane == lane and row.agent_type == agent_type and row.run_ref:
            grouped[(row.subject_sha or "", row.run_ref)].append(row)
    out: dict[str, list[Review]] = defaultdict(list)
    for (sha, ref), group in sorted(grouped.items()):
        verdict = next((r for r in group if r.kind == "verdict"), None)
        if verdict is None or not sha:
            continue
        out[sha].append(
            Review(
                run_ref=ref,
                verdict=verdict.verdict,
                findings=tuple(finding_of(r) for r in group if r.kind == "finding"),
                parsed=verdict.parse_status == "parsed",
                dirty=verdict.subject_dirty,
                definition_sha256=verdict.definition_sha256,
                served_model=verdict.served_model,
                run_outcome=verdict.run_outcome,
            )
        )
    return out


def _runs(get: Get, repo: str, workflow: str, sha: str) -> list[dict[str, Any]]:
    rows = _paged(get, f"/repos/{repo}/actions/workflows/{workflow}/runs?head_sha={sha}", "workflow_runs")
    return [
        {
            "created_at": epoch(r.get("created_at")),
            "updated_at": epoch(r.get("updated_at")),
            "conclusion": r.get("conclusion"),
            "event": r.get("event"),
        }
        for r in rows
    ]


def window_pr_numbers(get: Get, repo: str, day_from: str, day_to: str) -> tuple[list[int], dict[int, float]]:
    """PR numbers of the window's persona-verdict runs, and each PR's earliest run creation epoch (window runs only)."""
    runs = _paged(get, f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?created={day_from}..{day_to}", "workflow_runs")
    first: dict[int, float] = {}
    seen: dict[str, list[int]] = {}
    for run in runs:
        sha = str(run.get("head_sha") or "")
        if not sha:
            continue
        if sha not in seen:
            status, raw = get(f"/repos/{repo}/commits/{sha}/pulls?per_page=100")
            if status != 200:
                raise ReadError(f"http_{status}")
            seen[sha] = [int(p["number"]) for p in json.loads(raw) if isinstance(p, dict) and "number" in p]
        created = epoch(run.get("created_at")) or 0.0
        for number in seen[sha]:
            first[number] = min(first.get(number, created), created)
    return sorted(first), first


def _single(get: Get, path: str) -> dict[str, Any]:
    status, raw = get(path)
    if status != 200:
        raise ReadError(f"http_{status}")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ReadError("bad_shape")
    return doc


def pr_facts(
    get: Get,
    repo: str,
    number: int,
    actions: dict[str, list[Review]],
    in_session: dict[str, list[Review]],
) -> PrFacts:
    pr = _single(get, f"/repos/{repo}/pulls/{number}")
    files = _list(get, f"/repos/{repo}/pulls/{number}/files")
    commits = _list(get, f"/repos/{repo}/pulls/{number}/commits")
    tip = str((pr.get("head") or {}).get("sha") or "")
    heads: list[HeadFacts] = []
    for commit in commits:
        sha = str(commit.get("sha"))
        runs = _runs(get, repo, WORKFLOW, sha)
        if not runs and sha != tip:
            continue
        info = commit.get("commit") or {}
        message = str(info.get("message") or "")
        committer = commit.get("committer") or {}
        created = [r["created_at"] for r in runs if r["created_at"] is not None]
        heads.append(
            HeadFacts(
                sha=sha,
                committed_at=epoch((info.get("committer") or {}).get("date")) or 0.0,
                in_session=in_session.get(sha, []),
                actions=actions.get(sha, []),
                actions_created_at=min(created) if created else None,
                runs=runs,
                ci_runs=_runs(get, repo, CI_WORKFLOW, sha),
                update_branch=message.startswith(UPDATE_BRANCH_MESSAGE) and committer.get("login") == "web-flow",
                is_tip=sha == tip,
            )
        )
    return PrFacts(
        number=number,
        branch=str((pr.get("head") or {}).get("ref") or ""),
        state=str(pr.get("state") or ""),
        merged_at=epoch(pr.get("merged_at")),
        closed_at=epoch(pr.get("closed_at")),
        changed_paths=tuple(str(f.get("filename")) for f in files),
        heads=heads,
    )


def _list(get: Get, path: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    sep = "&" if "?" in path else "?"
    for page in range(1, 51):
        status, raw = get(f"{path}{sep}per_page=100&page={page}")
        if status != 200:
            raise ReadError(f"http_{status}")
        chunk = json.loads(raw)
        if not isinstance(chunk, list):
            raise ReadError("bad_shape")
        out += [c for c in chunk if isinstance(c, dict)]
        if len(chunk) < 100:
            return out
    raise ReadError("listing_not_complete")


def lookback_day(first_run_epoch: float) -> str:
    return day_of(first_run_epoch - timedelta(days=2).total_seconds())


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
    git: Git,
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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dual_run", description=__doc__.splitlines()[0])
    parser.add_argument("--persona", required=True)
    parser.add_argument("--day-from", required=True)
    parser.add_argument("--day-to", required=True)
    parser.add_argument("--profile", default=None)
    return parser


def _github_get(path: str) -> tuple[int, bytes]:
    return resolve_pr.request("GET", path, os.environ.get("GH_TOKEN"))


def earliest_run(get: Get, repo: str, number: int) -> float | None:
    """Creation epoch of the earliest persona-verdict run on any commit of the PR (so earlier heads are read whole)."""
    created = [
        r["created_at"]
        for c in _list(get, f"/repos/{repo}/pulls/{number}/commits")
        for r in _runs(get, repo, WORKFLOW, str(c.get("sha")))
        if r["created_at"] is not None
    ]
    return min(created) if created else None


def run(persona: str, day_from: str, day_to: str, profile: str | None, root: Path = ROOT) -> dict[str, object]:
    findings_read._days(day_from, day_to)
    git = make_git(root)
    reg = registration.load_registration(git, persona)
    repo = os.environ.get("GITHUB_REPOSITORY", findings_read.DEFAULT_REPO)
    numbers, first = window_pr_numbers(_github_get, repo, day_from, day_to)
    firsts = [first[n] for n in numbers] + [t for t in (earliest_run(_github_get, repo, n) for n in numbers) if t is not None]
    earliest = min(firsts, default=None)
    pr_day = day_of(earliest) if earliest is not None else day_from
    from scripts.telemetry_capture import read_route

    key = findings_read._registry_keys()[persona]
    actions_rows, _gaps = findings_read.read_actions(
        _github_get, repo, findings_read.verdict_app_id(root), min(pr_day, day_from), day_to
    )
    lookback = lookback_day(earliest) if earliest is not None else day_from
    in_rows = findings_read.read_in_session(
        read_route.make_routed_reader(profile).named, read_route.content_reader(profile), min(lookback, day_from), day_to
    )
    actions = reviews_by_head(actions_rows, key, "actions")
    in_session = reviews_by_head(in_rows, key, "in_session")
    prs = [pr_facts(_github_get, repo, n, actions, in_session) for n in numbers]
    ctx = pairing.Context(reg.row, pairing.branch_prefixes(git), pairing.advisory_reader(git, "code_reviewer"))
    outcomes = pair_window(prs, ctx)
    until = (datetime.fromisoformat(day_to).replace(tzinfo=UTC) + timedelta(days=1)).timestamp()
    return read_back(
        git,
        reg,
        outcomes,
        window={"day_from": day_from, "day_to": day_to},
        until=until,
        main_resets=count.main_resets(git, persona),
        judge_tree=tree_hash(git, REF, count.JUDGE_DIR),
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = run(args.persona, args.day_from, args.day_to, args.profile)
    except (ReadError, RegistrationError, GitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 -- the error line names a class, never a message, URL or value
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result, default=str, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
