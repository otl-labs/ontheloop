"""Read-only GitHub REST and lane-row gathering: window PRs, their heads, runs and the two lanes' reviews."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from scripts.persona_contracts.findings import FindingRow
from scripts.persona_contracts.findings_read import WORKFLOW, Get, ReadError, _paged
from scripts.personas.dual_run.model import Finding, HeadFacts, PrFacts, Review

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
