"""One pull request's persona-verdict Actions runs, resolved through GitHub reads only.

Heads come from the head branch's repository activity log: from the last push at or before the pull request opened to its
close. That keeps a head a force-push replaced and omits a commit that was never a pushed head (pulls/N/commits gets both
wrong). Runs are the persona-verdict.yml runs of the PR's open UTC days whose title names one of those heads. Any listing
that cannot be read whole raises ReadError with one class word, never a partial result. Residual: two open PRs whose
branches were pushed at the same commit share that head's runs, since a run title names only the commit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from scripts.persona_contracts import findings_read
from scripts.persona_contracts.findings_read import Get, ReadError

MAX_DAYS = 31
PAGE = 100


@dataclass(frozen=True)
class Run:
    run_id: str
    attempt: int
    conclusion: str
    head: str
    days: tuple[date, ...]


@dataclass(frozen=True)
class PrRuns:
    heads: tuple[str, ...]
    runs: tuple[Run, ...]


def _read(get: Get, path: str, kind: type) -> Any:
    status, raw = get(path)
    if status != 200:
        raise ReadError("rate_limited" if status in (403, 429) else f"http_{status}")
    try:
        doc = json.loads(raw)
    except ValueError:
        raise ReadError("bad_shape") from None
    if not isinstance(doc, kind):
        raise ReadError("bad_shape")
    return doc


def _at(value: Any) -> datetime:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ReadError("bad_shape") from None


def _span(first: datetime, last: datetime) -> list[date]:
    start, end = first.astimezone(timezone.utc).date(), last.astimezone(timezone.utc).date()
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _heads(get: Get, repo: str, branch: str, opened: datetime, closed: datetime | None) -> list[str]:
    path = f"/repos/{repo}/activity?ref={quote('refs/heads/' + branch, safe='/')}&per_page={PAGE}"
    entries = _read(get, path, list)
    pushes = sorted(
        ((_at(e.get("timestamp")), str(e.get("after"))) for e in entries if str(e.get("after") or "").strip("0")),
        key=lambda p: p[0],
    )
    if len(entries) >= PAGE and (not pushes or pushes[0][0] > opened):
        raise ReadError("listing_not_complete")
    before = [sha for at, sha in pushes if at <= opened]
    during = [sha for at, sha in pushes if at > opened and (closed is None or at <= closed)]
    heads = list(dict.fromkeys(before[-1:] + during))
    if not heads:
        raise ReadError("no_push_found")
    return heads


def resolve(get: Get, repo: str, number: int, day_from: date | None = None, day_to: date | None = None) -> PrRuns:
    """The pull request's pushed heads and their persona-verdict runs; day_from and day_to narrow the run listing."""
    pr = _read(get, f"/repos/{repo}/pulls/{number}", dict)
    head = pr.get("head") or {}
    if (head.get("repo") or {}).get("full_name") != repo or not head.get("ref"):
        raise ReadError("head_outside_repository")
    opened = _at(pr.get("created_at"))
    closed = _at(pr["closed_at"]) if pr.get("closed_at") else None
    heads = _heads(get, repo, str(head["ref"]), opened, closed)
    days = _span(opened, closed or datetime.now(timezone.utc))
    if day_from is not None and day_to is not None:
        days = [d for d in days if day_from <= d <= day_to]
    elif len(days) > MAX_DAYS:
        raise ReadError("range_too_wide")
    runs: dict[str, Run] = {}
    for day in days:
        for row in findings_read.day_runs(get, repo, day.isoformat()):
            title = findings_read.TITLE.match(str(row.get("display_title")))
            if row.get("event") != "workflow_run" or row.get("head_branch") != "main" or not title:
                continue
            if title.group(1) not in heads:
                continue
            created = _at(row.get("created_at"))
            runs[str(row.get("id"))] = Run(
                str(row.get("id")),
                int(row.get("run_attempt") or 1),
                str(row.get("conclusion") or "none"),
                title.group(1),
                tuple(_span(created, _at(row.get("updated_at") or row.get("created_at")))),
            )
    return PrRuns(tuple(heads), tuple(runs.values()))
