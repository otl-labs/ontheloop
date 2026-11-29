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


Index = dict[str, list[dict[str, Any]]]


def _day_runs(get: Get, repo: str, day: str) -> list[dict[str, Any]]:
    """Every persona-verdict.yml run created on one UTC day; a listing that cannot be read whole is listing_not_complete."""
    path = f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?created={day}"
    rows: list[dict[str, Any]] = []
    for page in range(1, findings_read.MAX_PAGES + 1):
        status, raw = get(f"{path}&per_page={findings_read.PER_PAGE}&page={page}")
        if status != 200:
            raise ReadError("rate_limited" if status in (403, 429) else f"http_{status}")
        try:
            doc = json.loads(raw)
            chunk, total = doc.get("workflow_runs"), doc.get("total_count")
        except (ValueError, AttributeError):
            raise ReadError("bad_shape") from None
        if not isinstance(chunk, list):
            raise ReadError("bad_shape")
        rows += [r for r in chunk if isinstance(r, dict)]
        if len(chunk) < findings_read.PER_PAGE:
            if isinstance(total, int) and total > len(rows):
                raise ReadError("listing_not_complete")
            return rows
    raise ReadError("listing_not_complete")


def verdict_run_index(get: Get, repo: str, day_from: str, day_to: str) -> Index:
    """Main's persona-verdict runs over the range, keyed by the PR head sha in the run title (never the run's head_sha)."""
    index: Index = defaultdict(list)
    for day in findings_read._days(day_from, day_to):
        for run in _day_runs(get, repo, day):
            match = findings_read.TITLE.match(str(run.get("display_title")))
            if not match or run.get("event") != "workflow_run" or run.get("head_branch") != "main":
                continue
            index[match.group(1)].append(
                {
                    "created_at": epoch(run.get("created_at")),
                    "updated_at": epoch(run.get("updated_at")),
                    "conclusion": run.get("conclusion"),
                    "event": run.get("event"),
                }
            )
    return index


def window_pr_numbers(get: Get, repo: str, day_from: str, day_to: str) -> tuple[list[int], dict[int, float], Index]:
    """PR numbers of the window's persona-verdict runs, each PR's earliest window run epoch, and the window's run index."""
    index = verdict_run_index(get, repo, day_from, day_to)
    first: dict[int, float] = {}
    for sha, runs in index.items():
        status, raw = get(f"/repos/{repo}/commits/{sha}/pulls?per_page=100")
        if status != 200:
            raise ReadError(f"http_{status}")
        created = min((r["created_at"] for r in runs if r["created_at"] is not None), default=0.0)
        for p in json.loads(raw):
            if isinstance(p, dict) and "number" in p:
                number = int(p["number"])
                first[number] = min(first.get(number, created), created)
    return sorted(first), first, index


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
    index: Index,
    pr: dict[str, Any],
) -> PrFacts:
    files = _list(get, f"/repos/{repo}/pulls/{number}/files")
    commits = _list(get, f"/repos/{repo}/pulls/{number}/commits")
    tip = str((pr.get("head") or {}).get("sha") or "")
    heads: list[HeadFacts] = []
    for commit in commits:
        sha = str(commit.get("sha"))
        runs = index.get(sha, [])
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


def earliest_run(get: Get, repo: str, number: int, index: Index) -> float | None:
    """Creation epoch of the earliest persona-verdict run on any commit of the PR (so earlier heads are read whole)."""
    created = [
        r["created_at"]
        for c in _list(get, f"/repos/{repo}/pulls/{number}/commits")
        for r in index.get(str(c.get("sha")), [])
        if r["created_at"] is not None
    ]
    return min(created) if created else None


def run(persona: str, day_from: str, day_to: str, profile: str | None, root: Path = ROOT) -> dict[str, object]:
    findings_read._days(day_from, day_to)
    git = make_git(root)
    reg = registration.load_registration(git, persona)
    repo = os.environ.get("GITHUB_REPOSITORY", findings_read.DEFAULT_REPO)
    numbers, first, index = window_pr_numbers(_github_get, repo, day_from, day_to)
    docs = {n: _single(_github_get, f"/repos/{repo}/pulls/{n}") for n in numbers}
    opened = [t for t in (epoch(d.get("created_at")) for d in docs.values()) if t is not None]
    if opened and day_of(min(opened)) < day_from:
        before = (datetime.fromisoformat(day_from) - timedelta(days=1)).date().isoformat()
        for sha, runs in verdict_run_index(_github_get, repo, day_of(min(opened)), before).items():
            index.setdefault(sha, []).extend(runs)
    firsts = [first[n] for n in numbers] + [
        t for t in (earliest_run(_github_get, repo, n, index) for n in numbers) if t is not None
    ]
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
    prs = [pr_facts(_github_get, repo, n, actions, in_session, index, docs[n]) for n in numbers]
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
