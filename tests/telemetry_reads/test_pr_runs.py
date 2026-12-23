"""Mirror tests for scripts/telemetry_reads/pr_runs.py with a fake GitHub get."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from scripts.persona_contracts.findings_read import ReadError
from scripts.telemetry_reads import pr_runs

pytestmark = pytest.mark.unit

REPO = "o/r"
FIRST, REPLACED, UNPUSHED, EARLY = "a" * 40, "b" * 40, "c" * 40, "d" * 40


def _pr(**over: Any) -> dict[str, Any]:
    return {
        "head": {"ref": "feature", "repo": {"full_name": REPO}},
        "created_at": "2026-10-01T10:00:00Z",
        "closed_at": "2026-10-02T10:00:00Z",
        **over,
    }


def _push(at: str, after: str) -> dict[str, Any]:
    return {"timestamp": at, "after": after, "activity_type": "push"}


def _run(run_id: int, sha: str, **over: Any) -> dict[str, Any]:
    return {
        "id": run_id,
        "run_attempt": 1,
        "conclusion": "success",
        "event": "workflow_run",
        "head_branch": "main",
        "display_title": f"persona-verdict pull_request {sha}",
        "created_at": "2026-10-01T11:00:00Z",
        "updated_at": "2026-10-01T11:10:00Z",
        **over,
    }


def _get(pr: Any = None, pushes: Any = None, runs: list[dict[str, Any]] | None = None, status: dict[str, int] | None = None):
    def get(path: str) -> tuple[int, bytes]:
        kind = "pulls" if "/pulls/" in path else "activity" if "/activity" in path else "runs"
        if status and kind in status:
            return status[kind], b"{}"
        if kind == "pulls":
            body: Any = _pr() if pr is None else pr
        elif kind == "activity":
            assert "ref=refs/heads/feature" in path
            body = [_push("2026-10-01T09:00:00Z", FIRST)] if pushes is None else pushes
        else:
            day = path.split("created=")[1].split("&")[0]
            chunk = [r for r in runs or [] if r["created_at"].startswith(day)]
            body = {"workflow_runs": chunk, "total_count": len(chunk)}
        return 200, json.dumps(body).encode()

    return get


def test_heads_are_the_pushed_heads_and_runs_match_their_titles() -> None:
    pushes = [
        _push("2026-10-02T11:00:00Z", UNPUSHED),
        _push("2026-10-01T12:00:00Z", REPLACED),
        _push("2026-10-01T09:00:00Z", FIRST),
        _push("2026-10-01T08:00:00Z", EARLY),
        _push("2026-10-01T12:30:00Z", "0" * 40),
    ]
    runs = [
        _run(1, FIRST),
        _run(2, REPLACED),
        _run(3, UNPUSHED),
        _run(4, EARLY),
        _run(5, FIRST, event="push"),
        _run(6, FIRST, head_branch="feature"),
    ]
    found = pr_runs.resolve(_get(pushes=pushes, runs=runs), REPO, 7)
    assert found.heads == (FIRST, REPLACED)
    assert [(r.run_id, r.head) for r in found.runs] == [("1", FIRST), ("2", REPLACED)]


def test_a_rerun_adds_its_later_day() -> None:
    runs = [_run(1, FIRST, run_attempt=2, updated_at="2026-10-03T01:00:00Z")]
    (run,) = pr_runs.resolve(_get(runs=runs), REPO, 7).runs
    assert run.attempt == 2 and run.days == (date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3))


def test_every_unreadable_listing_raises_a_typed_error() -> None:
    full = [_push("2026-10-01T12:00:00Z", FIRST)] * pr_runs.PAGE
    long_pr = _pr(created_at="2026-08-01T00:00:00Z")
    cases: list[tuple[str, Any]] = [
        ("listing_not_complete", _get(pushes=full)),
        ("no_push_found", _get(pushes=[])),
        ("head_outside_repository", _get(pr=_pr(head={"ref": "feature", "repo": {"full_name": "fork/r"}}))),
        ("head_outside_repository", _get(pr=_pr(head={"ref": "feature", "repo": None}))),
        ("range_too_wide", _get(pr=long_pr, pushes=[_push("2026-07-31T00:00:00Z", FIRST)])),
        ("http_404", _get(status={"pulls": 404})),
        ("rate_limited", _get(status={"activity": 403})),
        ("http_500", _get(status={"runs": 500})),
        ("bad_shape", _get(pr=[])),
        ("bad_shape", _get(pushes=[_push("yesterday", FIRST)])),
    ]
    for word, get in cases:
        with pytest.raises(ReadError) as caught:
            pr_runs.resolve(get, REPO, 7)
        assert str(caught.value) == word
    narrowed = pr_runs.resolve(
        _get(pr=long_pr, pushes=[_push("2026-07-31T00:00:00Z", FIRST)], runs=[_run(1, FIRST)]),
        REPO,
        7,
        date(2026, 10, 1),
        date(2026, 10, 1),
    )
    assert [r.run_id for r in narrowed.runs] == ["1"]
