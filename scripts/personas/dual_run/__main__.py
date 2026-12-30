"""CLI: python -m scripts.personas.dual_run --persona code_reviewer --day-from D --day-to D [--profile P].

Read-only. Prints one JSON object (see readback.read_back). Exit 0 on success, 1 on a typed error line naming a class
word only, never a body, token or value.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.ci.push_scope import confined_to_plans
from scripts.persona_contracts import findings_read
from scripts.persona_contracts.findings import FindingRow
from scripts.persona_contracts.findings_read import Get, ReadError, _paged
from scripts.persona_contracts.github_reads import each, read_once
from scripts.personas import resolve_pr
from scripts.personas.dual_run import count, pairing, plan_pairing, records, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review
from scripts.personas.dual_run.registration import REF, Git, GitError, RegistrationError, make_git, tree_hash

ROOT = Path(__file__).resolve().parents[3]
_HEX = re.compile(r"^[0-9a-f]+$")
CI_WORKFLOW = "ci.yml"
UPDATE_BRANCH_MESSAGE = "Merge branch"


def epoch(stamp: Any) -> float | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def day_of(value: float) -> str:
    return datetime.fromtimestamp(value, UTC).date().isoformat()


_ANCHOR_LINE = re.compile(r"(.+):(\d+)")
_ANCHOR_ID = re.compile(r"(.+):(\d+):[^:]*")


def finding_of(row: FindingRow) -> Finding:
    anchor = row.anchor or ""
    found = _ANCHOR_LINE.fullmatch(anchor) or _ANCHOR_ID.fullmatch(anchor)
    file, line = (found.group(1), int(found.group(2))) if found else (anchor, None)
    return Finding(file, line, row.severity, row.finding_id)


def reviews_by_head(
    rows: list[FindingRow], agent_type: str, lane: str, valid: tuple[str, ...] = ("PROCEED", "REVISE")
) -> dict[str, list[Review]]:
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
                valid_verdicts=valid,
                source_event_id=verdict.source_event_id,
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


def verdict_run_index(get: Get, repo: str, day_from: str, day_to: str) -> Index:
    """Main's persona-verdict runs over the range, keyed by the PR head sha in the run title (never the run's head_sha)."""
    index: Index = defaultdict(list)
    for day in findings_read._days(day_from, day_to):
        for run in findings_read.day_runs(get, repo, day):
            match = findings_read.TITLE.match(str(run.get("display_title")))
            if not match or run.get("event") != "workflow_run" or run.get("head_branch") != "main":
                continue
            index[match.group(1)].append(
                {
                    "created_at": epoch(run.get("created_at")),
                    "updated_at": epoch(run.get("updated_at")),
                    "conclusion": run.get("conclusion"),
                    "event": run.get("event"),
                    "base_sha": run.get("head_sha"),
                }
            )
    return index


def window_pr_numbers(
    get: Get, repo: str, day_from: str, day_to: str
) -> tuple[list[int], dict[int, float], Index, dict[str, list[int]]]:
    """PR numbers of the window's verdict runs, each PR's earliest run epoch, the run index and each head's PR numbers."""
    index = verdict_run_index(get, repo, day_from, day_to)

    def pulls(sha: str) -> list[int]:
        status, raw = get(f"/repos/{repo}/commits/{sha}/pulls?per_page=100")
        if status != 200:
            raise ReadError(f"http_{status}")
        return [int(p["number"]) for p in json.loads(raw) if isinstance(p, dict) and "number" in p]

    of_head = dict(zip(index, each(pulls, list(index)), strict=True))
    first: dict[int, float] = {}
    for sha, runs in index.items():
        created = min((r["created_at"] for r in runs if r["created_at"] is not None), default=0.0)
        for number in of_head[sha]:
            first[number] = min(first.get(number, created), created)
    return sorted(first), first, index, of_head


def _single(get: Get, path: str) -> dict[str, Any]:
    status, raw = get(path)
    if status != 200:
        raise ReadError(f"http_{status}")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ReadError("bad_shape")
    return doc


def key_abbreviated(prs: list[PrFacts], in_session: dict[str, list[Review]]) -> None:
    """Attach each abbreviated (7 to 39 hex) in-session key to the one window head sha it uniquely prefixes.

    Reuses the Review objects the dict already holds. Rebinds head.in_session (never appends in place): pr_facts
    aliases the dict's own list for a full-sha key. No match or several distinct shas leaves the key unkeyed.
    """
    heads = [h for pr in prs for h in pr.heads]
    for key, reviews in in_session.items():
        if not 7 <= len(key) < 40 or not _HEX.match(key):
            continue
        matched = [h for h in heads if h.sha.startswith(key)]
        if len({h.sha for h in matched}) != 1:
            continue
        for head in matched:
            head.in_session = [*head.in_session, *reviews]


def pr_facts(
    get: Get,
    repo: str,
    number: int,
    actions: dict[str, list[Review]],
    in_session: dict[str, list[Review]],
    index: Index,
    pr: dict[str, Any],
    changed_paths: tuple[str, ...] | None = None,
    other_kind: bool = False,
) -> PrFacts:
    """One PR's facts; a PR of the *other_kind* is never paired, so none of its heads' CI runs are read."""
    if changed_paths is None:
        changed_paths = tuple(str(f.get("filename")) for f in _list(get, f"/repos/{repo}/pulls/{number}/files"))
    commits = _list(get, f"/repos/{repo}/pulls/{number}/commits")
    tip = str((pr.get("head") or {}).get("sha") or "")
    heads: list[HeadFacts] = []
    kept = [c for c in commits if index.get(str(c.get("sha")), []) or str(c.get("sha")) == tip]
    shas = [str(c.get("sha")) for c in kept]
    ci = {} if other_kind else dict(zip(shas, each(lambda s: _runs(get, repo, CI_WORKFLOW, s), shas), strict=True))
    for commit in kept:
        sha = str(commit.get("sha"))
        runs = index.get(sha, [])
        info = commit.get("commit") or {}
        message = str(info.get("message") or "")
        committer = commit.get("committer") or {}
        created = [r["created_at"] for r in runs if r["created_at"] is not None]
        first = min((r for r in runs if r["created_at"] is not None), key=lambda r: r["created_at"], default=None)
        heads.append(
            HeadFacts(
                sha=sha,
                committed_at=epoch((info.get("committer") or {}).get("date")) or 0.0,
                in_session=in_session.get(sha, []),
                actions=actions.get(sha, []),
                actions_created_at=min(created) if created else None,
                runs=runs,
                ci_runs=ci.get(sha, []),
                update_branch=message.startswith(UPDATE_BRANCH_MESSAGE) and committer.get("login") == "web-flow",
                is_tip=sha == tip,
                base_sha=str(first["base_sha"]) if first and first.get("base_sha") else None,
            )
        )
    return PrFacts(
        number=number,
        branch=str((pr.get("head") or {}).get("ref") or ""),
        state=str(pr.get("state") or ""),
        merged_at=epoch(pr.get("merged_at")),
        closed_at=epoch(pr.get("closed_at")),
        changed_paths=changed_paths,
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


def of_other_kind(changed_paths: tuple[str, ...], unit: str) -> bool:
    """True for a PR the row's unit never pairs: a plan PR for a code unit, a code PR for plan_pr."""
    return confined_to_plans(set(changed_paths)) != (unit == "plan_pr")


def pair_window(prs: list[PrFacts], ctx: pairing.Context) -> list[count.PrOutcome]:
    out: list[count.PrOutcome] = []
    for pr in prs:
        if of_other_kind(pr.changed_paths, ctx.row.unit):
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
    recs = records.load_records(
        git, reg.persona, until=until, epoch_time=reg.records_epoch_time, disposition=reg.row.disposition
    )
    found = _disagreements(prs)
    undisposed = [d for d in found if records.record_name(d["head_sha"], d["subject"]) not in recs.names]
    validity = dict(reads.validity)
    if recs.tampered or recs.invalid:
        validity["valid"] = False
        validity["records_tampered"] = recs.tampered
        validity["records_invalid"] = recs.invalid
    out = {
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
                        "in_session_revise": h.detail.get("in_session_revise") if h.in_session_run_ref is not None else None,
                        **(
                            {"in_session_dropped": h.detail["in_session_dropped"]}
                            if h.detail.get("in_session_dropped")
                            else {}
                        ),
                        **({"cite_difference": h.detail["cite_difference"]} if h.detail.get("cite_difference") else {}),
                        **({"alignment": h.detail["alignment"]} if h.detail.get("alignment") else {}),
                    }
                    for h in p.heads
                ],
            }
            for p in reads.prs
        ],
        "n_rule_inputs": count.n_rule_inputs(reads.prs),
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
        "strengths": records.strengths(recs.valid, found, records.vocabularies(reg.row.disposition)),
    }
    if reg.row.unit == "plan_pr":
        heads = [h for p in reads.prs for h in p.heads]
        out["missed_tracked_share"] = reads.ceilings.get("missed_tracked_share")
        out["carried_heads"] = sum(h.skip_reason == "carried" for h in heads)
        out["stale_scout_heads"] = sum(h.skip_reason == "stale_scout" for h in heads)
    if reads.alignment is not None:
        out["alignment"] = reads.alignment
    return out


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


def read_day() -> str:
    return datetime.now(UTC).date().isoformat()


def read_through_day(docs: list[dict[str, Any]], day_to: str) -> str:
    """The latest window PR end day (merged_at or closed_at, the earlier; the read day while open), never before day_to."""
    today = read_day()
    ends = []
    for doc in docs:
        stamps = [t for t in (epoch(doc.get("merged_at")), epoch(doc.get("closed_at"))) if t is not None]
        ends.append(day_of(min(stamps)) if doc.get("state") != "open" and stamps else today)
    return max(day_to, min(today, max(ends))) if ends else day_to


def _show_at(git: Git, repo: str) -> plan_pairing.ShowAt:
    """git show of a path at a rev when the clone holds it, else the REST raw contents at the ref, once per (rev, path)."""
    asked: dict[tuple[str, str], str | None] = {}

    def at(rev: str, path: str) -> str | None:
        if (rev, path) not in asked:
            asked[rev, path] = read(rev, path)
        return asked[rev, path]

    def read(rev: str, path: str) -> str | None:
        text = registration.show(git, rev, path)
        if text is not None:
            return text
        status, raw = resolve_pr.request(
            "GET",
            f"/repos/{repo}/contents/{urllib.parse.quote(path)}?ref={urllib.parse.quote(rev)}",
            os.environ.get("GH_TOKEN"),
            accept="application/vnd.github.raw+json",
        )
        if status == 404:
            return None
        if status != 200:
            raise ReadError(f"http_{status}")
        return raw.decode("utf-8", errors="replace")

    return at


@dataclass
class Window:
    """The window's PR facts after the lanes' reviews are attached, plus what the read-back needs to count them."""

    reg: registration.Registration
    git: Git
    repo: str
    app_id: int
    through: str
    prs: list[PrFacts]
    ctx: pairing.Context
    docs: dict[int, dict[str, Any]]
    lookback: str
    named: Any
    content: Any


def window_facts(persona: str, day_from: str, day_to: str, profile: str | None, root: Path = ROOT) -> Window:
    """Every window PR's facts with both lanes' reviews, plan-PR enrichment included (the read-back's reading glue)."""
    findings_read._days(day_from, day_to)
    git = make_git(root)
    reg = registration.load_registration(git, persona)
    repo = os.environ.get("GITHUB_REPOSITORY", findings_read.DEFAULT_REPO)
    get = read_once(_github_get)
    numbers, first, index, of_head = window_pr_numbers(get, repo, day_from, day_to)
    docs = dict(zip(numbers, each(lambda n: _single(get, f"/repos/{repo}/pulls/{n}"), numbers), strict=True))
    files = each(lambda n: _list(get, f"/repos/{repo}/pulls/{n}/files"), numbers)
    paths = {n: tuple(str(f.get("filename")) for f in listed) for n, listed in zip(numbers, files, strict=True)}
    other = {n for n in numbers if of_other_kind(paths[n], reg.row.unit)}
    opened = [t for t in (epoch(d.get("created_at")) for d in docs.values()) if t is not None]
    if opened and day_of(min(opened)) < day_from:
        before = (datetime.fromisoformat(day_from) - timedelta(days=1)).date().isoformat()
        for sha, runs in verdict_run_index(get, repo, day_of(min(opened)), before).items():
            index.setdefault(sha, []).extend(runs)
    firsts = [first[n] for n in numbers] + [
        t for t in each(lambda n: earliest_run(get, repo, n, index), numbers) if t is not None
    ]
    earliest = min(firsts, default=None)
    through = read_through_day(list(docs.values()), day_to)
    if through > day_to:
        after = (datetime.fromisoformat(day_to) + timedelta(days=1)).date().isoformat()
        for sha, runs in verdict_run_index(get, repo, after, through).items():
            index.setdefault(sha, []).extend(runs)
    pr_day = day_of(earliest) if earliest is not None else day_from
    from scripts.telemetry_capture import read_route

    key = findings_read._registry_keys()[persona]
    app_id = findings_read.verdict_app_id(root)
    start = min(pr_day, day_from)
    skipped_heads = {sha for sha, of in of_head.items() if of and all(n in other for n in of)}
    only = set(findings_read.listed_heads(get, repo, start, through)) - skipped_heads if skipped_heads else None
    actions_rows, gaps = findings_read.read_actions(get, repo, app_id, start, through, only)
    lookback = lookback_day(earliest) if earliest is not None else day_from
    named, content = read_route.make_routed_reader(profile).named, read_route.content_reader(profile)
    valid = (*reg.row.verdicts.blocking, *reg.row.verdicts.clear)
    rounds: dict[str, list[Review]] = {}
    if reg.row.unit == "plan_pr":
        in_rows, _ = findings_read.read_in_session_subjects(named, content, min(lookback, day_from), through, key)
        rounds = plan_pairing.reviews(in_rows, key, "in_session", lambda r: r.subject_sha, valid)
        in_session = rounds if reg.row.subject_key == "plan_blob" else {}
    else:
        in_rows = findings_read.read_in_session(named, content, min(lookback, day_from), through, key)
        in_session = reviews_by_head(in_rows, key, "in_session", valid)
    if reg.row.unit == "plan_pr":
        actions = plan_pairing.reviews(actions_rows, key, "actions", lambda r: r.subject_sha, valid)
    else:
        actions = reviews_by_head(actions_rows, key, "actions", valid)
    prs = [pr_facts(get, repo, n, actions, in_session, index, docs[n], paths[n], n in other) for n in numbers]
    key_abbreviated(prs, in_session)
    if reg.row.unit == "plan_pr":
        carried = {
            g["head_sha"]: plan_pairing.carried_origin(get, repo, app_id, g["head_sha"], persona)
            for g in gaps
            if g.get("reason") == "carried" and g.get("route") == persona
        }
        show_at = _show_at(git, repo)
        trees = plan_pairing.tree_loader(show_at)
        rescout = plan_pairing.rescout_heads(gaps, persona)
        for facts in [f for f in prs if int(f.number) not in other]:
            plan_pairing.enrich(facts, reg.row, persona, show_at, trees, rounds, carried, rescout)
    ctx = pairing.Context(reg.row, pairing.branch_prefixes(git), pairing.advisory_reader(git, persona))
    return Window(reg, git, repo, app_id, through, prs, ctx, docs, min(lookback, day_from), named, content)


def run(persona: str, day_from: str, day_to: str, profile: str | None, root: Path = ROOT) -> dict[str, object]:
    win = window_facts(persona, day_from, day_to, profile, root)
    reg, git, through = win.reg, win.git, win.through
    outcomes = pair_window(win.prs, win.ctx)
    until = (datetime.fromisoformat(through).replace(tzinfo=UTC) + timedelta(days=1)).timestamp()
    return read_back(
        git,
        reg,
        outcomes,
        window={"day_from": day_from, "day_to": day_to, "read_through": through},
        until=until,
        main_resets=count.main_resets(git, persona, reg.row) if count.row_extras(reg.row) else count.main_resets(git, persona),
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
