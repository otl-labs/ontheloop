"""Fakes for the telemetry sweep tests: a fake GitHub API, a fake writer client and rows-zip builders."""

from __future__ import annotations

import io
import json
import urllib.parse
import warnings
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.personas import telemetry_send as ts
from scripts.personas.execute import registry_key
from scripts.telemetry_capture.transport import Budget

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
AGENT = registry_key(ROOT, "code_reviewer")
BASELINE = "2026-11-25T00:00:00Z"


def make_zip(members: dict[str, bytes], duplicate: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(buffer, "w") as archive:
        warnings.simplefilter("ignore")
        for name, data in members.items():
            archive.writestr(name, data)
        if duplicate:
            archive.writestr(duplicate, b"{}")
    return buffer.getvalue()


def document(rid: int, job: str = "run", **changes: Any) -> dict[str, Any]:
    agent = {
        "event_kind": "open",
        "host_run_ref": f"gha:{rid}/1/{job}/1",
        "workflow_run_id": str(rid),
        "agent_type": AGENT,
    }
    doc = {
        "producer": "litellm",
        "parser_version": 2,
        "producer_version": "litellm-2",
        "diagnostics": {},
        "batches": [{"table": "telemetry_agents", "rows": [agent]}],
    }
    return doc | changes


def telemetry_zip(rid: int, job: str = "run", **changes: Any) -> bytes:
    return make_zip(
        {"code_reviewer.json": b"{}", "telemetry-code_reviewer.json": json.dumps(document(rid, job, **changes)).encode()}
    )


def listing(runs: list[dict[str, Any]], path: str) -> tuple[list[dict[str, Any]], int]:
    """One page and total_count as GitHub serves them: rows in the created range, newest first; past the first 1,000
    results the page is empty and total_count reads 0."""
    query = dict(urllib.parse.parse_qsl(path.partition("?")[2]))
    low, _, high = query["created"].removeprefix(">=").partition("..")

    def inside(run: dict[str, Any]) -> bool:
        created = run.get("created_at")
        if not isinstance(created, str) or not created.endswith("Z"):
            return not high
        return low <= created and (not high or created <= high)

    rows = sorted((r for r in runs if inside(r)), key=lambda r: str(r.get("created_at")), reverse=True)
    size, page = int(query["per_page"]), int(query["page"])
    return rows[:1000][(page - 1) * size : page * size], len(rows) if (page - 1) * size < 1000 else 0


def listing_page(runs: list[dict[str, Any]], path: str) -> list[dict[str, Any]]:
    return listing(runs, path)[0]


def github_runs(runs: list[dict[str, Any]]) -> Any:
    """A request() that answers every run listing from runs and every other path with the repository record."""

    def request(method: str, path: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        if "/runs?" not in path:
            return 200, b'{"id": 7}'
        page, total = listing(runs, path)
        return 200, json.dumps({"total_count": total, "workflow_runs": page}).encode()

    return request


class FakeGitHub:
    def __init__(self) -> None:
        self.repo_id = 7
        self.runs: list[dict[str, Any]] = []
        self.artifacts: dict[int, list[dict[str, Any]]] = {}
        self.jobs: dict[int, list[dict[str, Any]]] = {}
        self.zips: dict[int, bytes] = {}
        self.fail: dict[str, int] = {}
        self.raise_on: str | None = None
        self.paths: list[str] = []
        self.redirects: list[tuple[str, str]] = []
        self.bodies: list[str] = []
        self.body_override: bytes | None = None
        self.fail_first: list[list[Any]] = []
        self.filter_hidden: set[int] = set()

    def add_run(self, rid: int, hours_ago: float = 2, attempt: int = 1, filter_hidden: bool = False, **record: Any) -> None:
        if filter_hidden:
            self.filter_hidden.add(rid)
        run = {
            "id": rid,
            "run_attempt": attempt,
            "created_at": (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "completed",
            "head_branch": "main",
            "path": ts.WORKFLOW_PATH,
            "event": "workflow_run",
            "repository": {"id": self.repo_id},
            "head_repository": {"id": self.repo_id},
        }
        self.runs.append(run | record)

    def add_artifact(self, rid: int, data: bytes, name: str = "persona-verdict-results-1", **fields: Any) -> int:
        aid = rid * 10 + len(self.artifacts.get(rid, []))
        row = {"id": aid, "name": name, "size_in_bytes": len(data), "expired": False} | fields
        self.artifacts.setdefault(rid, []).append(row)
        self.zips[aid] = data
        return aid

    def request(self, method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        path = url.split("api.github.com")[-1]
        self.paths.append(path)
        for entry in self.fail_first:
            needle, exact, answer, left = entry
            if left > 0 and (path == needle if exact else needle in path):
                entry[3] = left - 1
                if isinstance(answer, BaseException):
                    raise answer
                return answer if isinstance(answer, tuple) else (answer, b"{}")
        if self.raise_on and self.raise_on in path:
            raise OSError("boom")
        for needle, status in self.fail.items():
            if needle in path:
                return status, b"{}"
        if "/workflows/" in path:
            rows = self.runs
            if "status=completed" in path:
                rows = [r for r in rows if r.get("status") == "completed" and r["id"] not in self.filter_hidden]
            return 200, json.dumps({"workflow_runs": listing_page(rows, path)}).encode()
        if path.endswith("/artifacts?per_page=100"):
            rid = int(path.split("/runs/")[1].split("/")[0])
            return 200, json.dumps({"artifacts": self.artifacts.get(rid, [])}).encode()
        if "/jobs?" in path:
            rid = int(path.split("/runs/")[1].split("/")[0])
            return 200, json.dumps({"jobs": self.jobs.get(rid, [])}).encode()
        return 200, json.dumps({"id": self.repo_id}).encode()

    def fetch_redirect(self, url: str, token: str) -> tuple[int, str | None]:
        self.redirects.append((url, token))
        return 302, f"https://storage.example/{url.split('/artifacts/')[1].split('/')[0]}"

    def fetch_body(self, url: str, cap: int) -> tuple[int, bytes]:
        self.bodies.append(url)
        if self.body_override is not None:
            return 200, self.body_override[: cap + 1]
        return 200, self.zips[int(url.rsplit("/", 1)[1])][: cap + 1]


class FakeWriter:
    def __init__(self, statuses: list[int] | None = None) -> None:
        self.statuses = statuses or []
        self.payloads: list[dict[str, Any]] = []
        self.budget = Budget.start(600)

    def invoke(self, payload: dict[str, Any]) -> tuple[int, Any]:
        self.payloads.append(payload)
        status = self.statuses.pop(0) if self.statuses else 200
        return status, {"ok": True, "tables": {}} if status == 200 else {"error_type": "boom"}


def install_api(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("GH_TOKEN", "gh-token-value")
    monkeypatch.setattr(ts, "request", fake.request)
    monkeypatch.setattr(ts, "_fetch_redirect", fake.fetch_redirect)
    monkeypatch.setattr(ts, "_fetch_body", fake.fetch_body)
    monkeypatch.setattr(ts, "_utcnow", lambda: NOW)
    monkeypatch.setattr(ts, "project_ref_home", lambda root: "project")
    monkeypatch.setattr(ts.time, "sleep", lambda _s: None)
    return fake


def install_writer(monkeypatch: pytest.MonkeyPatch) -> FakeWriter:
    client = FakeWriter()
    protocol = SimpleNamespace(max_items=10, inline_threshold_bytes=100000, cap_bytes=1000000)
    monkeypatch.setattr(ts, "make_client", lambda env, state, budget: client)
    monkeypatch.setattr(ts, "_describe", lambda c: (protocol, "catalog"))
    return client


def sweep(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *, cursor: bool = True, dry: bool = False
) -> tuple[int, str, str]:
    path = tmp_path / "cursor.json"
    if cursor and not path.exists():
        path.write_text(json.dumps({"baseline_at": BASELINE, "runs": {}}), encoding="utf-8")
    argv = ["--repo", "otl-labs/ontheloop", "--cursor", str(path)] + (["--dry-run"] if dry else [])
    code = ts.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def count(out: str, name: str) -> int:
    line = next(x for x in out.splitlines() if x.startswith("PERSONA_TELEMETRY_SEND runs="))
    return int(next(p for p in line.split() if p.startswith(f"{name}=")).split("=")[1])
