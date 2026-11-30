"""A realistic GitHub fake for the dual-run read-back: persona-verdict runs are workflow_run runs keyed by the title."""

from __future__ import annotations

import json
import re
from typing import Any

BASE_SHA = "ba5e" * 10


def sha(tag: str) -> str:
    """A 40-hex sha built from a short hex tag (findings_read.TITLE needs 40 hex)."""
    return (tag * 40)[:40]


def verdict_run(title_sha: str, created_at: str, **over: Any) -> dict[str, Any]:
    """A persona-verdict.yml run as GitHub lists it: head_sha is the base sha, the PR head is in the title."""
    run: dict[str, Any] = {
        "head_sha": BASE_SHA,
        "head_branch": "main",
        "event": "workflow_run",
        "display_title": f"persona-verdict pull_request {title_sha}",
        "created_at": created_at,
        "updated_at": created_at,
        "conclusion": "success",
    }
    run.update(over)
    return run


def _commit(sha_: str, when: str, message: str = "x", login: str = "u") -> dict[str, Any]:
    return {"sha": sha_, "committer": {"login": login}, "commit": {"message": message, "committer": {"date": when}}}


class FakeGet:
    def __init__(
        self,
        commits: list[dict[str, Any]],
        tip: str,
        verdict_runs: list[dict[str, Any]] | None = None,
        ci_runs: dict[str, list[dict[str, Any]]] | None = None,
        commit_pulls: dict[str, list[int]] | None = None,
        pr_created_at: str = "2026-11-26T08:00:00Z",
        total_count: dict[str, int] | None = None,
        pr_state: str = "closed",
        merged_at: str | None = "2026-11-28T12:00:00Z",
        closed_at: str | None = "2026-11-28T12:00:00Z",
    ) -> None:
        self.commits, self.tip = commits, tip
        self.verdict_runs, self.ci_runs, self.commit_pulls = verdict_runs or [], ci_runs or {}, commit_pulls or {}
        self.pr_created_at, self.total_count = pr_created_at, total_count or {}
        self.pr_state, self.merged_at, self.closed_at = pr_state, merged_at, closed_at
        self.paths: list[str] = []

    def _listing(self, path: str, rows: list[dict[str, Any]], total: int | None = None) -> tuple[int, bytes]:
        page = re.search(r"[?&]page=(\d+)", path)
        body = {
            "workflow_runs": rows if page and page.group(1) == "1" else [],
            "total_count": len(rows) if total is None else total,
        }
        return 200, json.dumps(body).encode()

    def __call__(self, path: str) -> tuple[int, bytes]:
        self.paths.append(path)
        if "/pulls/7/files" in path:
            return 200, json.dumps([{"filename": "scripts/a.py"}]).encode()
        if "/pulls/7/commits" in path:
            return 200, json.dumps(self.commits).encode()
        if path.endswith("/pulls/7") or "/pulls/7?" in path:
            doc = {
                "state": self.pr_state,
                "created_at": self.pr_created_at,
                "merged_at": self.merged_at,
                "closed_at": self.closed_at,
                "head": {"sha": self.tip, "ref": "claude/x"},
            }
            return 200, json.dumps(doc).encode()
        pulls = re.search(r"/commits/([0-9a-f]+)/pulls", path)
        if pulls:
            return 200, json.dumps([{"number": n} for n in self.commit_pulls.get(pulls.group(1), [])]).encode()
        if "/actions/workflows/persona-verdict.yml/runs" in path:
            day = re.search(r"created=(\d{4}-\d{2}-\d{2})", path)
            if not day:
                return 404, b""
            rows = [r for r in self.verdict_runs if str(r["created_at"]).startswith(day.group(1))]
            return self._listing(path, rows, self.total_count.get(day.group(1)))
        if "/actions/workflows/ci.yml/runs" in path:
            head = re.search(r"head_sha=([0-9a-f]+)", path)
            return self._listing(path, self.ci_runs.get(head.group(1), []) if head else [])
        return 404, b""
