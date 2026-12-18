"""Fakes for the transcript ingest sweep tests: fake S3 staged store, fake writer client, results zips, fake contents API."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.personas import resolve_pr
from scripts.personas import transcript_ingest as ti
from scripts.personas.transcript_ingest_cursor import empty
from scripts.telemetry_capture.transport import Budget
from src.common.ducklake_telemetry_blobstore import BlobStoreUnavailableError
from src.common.ducklake_telemetry_staged_store import EXPLICIT_DENY
from src.telemetry import staging
from tests.personas.telemetry_send_fakes import NOW, FakeGitHub, install_api, make_zip

REPO = "otl-labs/ontheloop"
SHA = "a" * 40
VERB = ti.ACTION


def key(rid: int, route: str, job: str = "run", attempt: int = 1) -> str:
    return staging.staging_key(str(rid), attempt, job, route)


def telemetry_member(attempt: int | list[Any]) -> bytes:
    values = attempt if isinstance(attempt, list) else [attempt]
    rows = [{"execution_attempt": v} for v in values]
    return json.dumps({"batches": [{"table": "telemetry_sessions", "rows": rows}]}).encode()


def results_zip(routes: dict[str, str | None], attempt: int | list[Any] | None = 1) -> bytes:
    """One results artifact: each route's result file, its telemetry member carrying the producing attempt (None omits it),
    plus its transcript status file when the text is not None."""
    members: dict[str, bytes] = {}
    for route, text in routes.items():
        members[f"{route}.json"] = b"{}"
        if attempt is not None:
            members[f"telemetry-{route}.json"] = telemetry_member(attempt)
        if text is not None:
            members[f"transcript-{route}.status"] = text.encode()
    return make_zip(members)


class FakeS3:
    def __init__(self) -> None:
        self.keys: list[tuple[str, Any]] = []
        self.fail: Exception | None = None
        self.probe = EXPLICIT_DENY
        self.probes: list[str] = []

    def add(self, rid: int, route: str, hours_ago: float = 1, job: str = "run", attempt: int = 1) -> str:
        name = key(rid, route, job, attempt)
        self.keys.append((name, NOW - timedelta(hours=hours_ago)))
        return name

    def list_staged(self, prefix: str) -> list[tuple[str, Any]]:
        if self.fail is not None:
            raise self.fail
        return list(self.keys)

    def probe_staged(self, name: str) -> str:
        self.probes.append(name)
        return self.probe


class FakeVerb:
    """The writer client: describe through invoke, one scripted answer per route through invoke_once."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {}
        self.calls: list[dict[str, Any]] = []
        self.actions: list[str] = [VERB]
        self.describe: tuple[int, Any] | None = None
        self.budget = Budget.start(170)

    def invoke(self, payload: dict[str, Any]) -> tuple[int, Any]:
        if self.describe is not None:
            return self.describe
        return 200, {"actions": self.actions}

    def invoke_once(self, payload: dict[str, Any]) -> tuple[int, Any]:
        self.calls.append(payload)
        answer = self.answers.get(payload["route"], (200, {"ok": True, "complete": True}))
        if isinstance(answer, BaseException):
            raise answer
        return answer


class ContentsGitHub(FakeGitHub):
    def __init__(self) -> None:
        super().__init__()
        self.markers: dict[str, int] = {}
        self.remaining = 4000
        self.hidden: set[int] = set()

    def add_run(self, rid: int, hours_ago: float = 2, attempt: int = 1, filter_hidden: bool = False, **record: Any) -> None:
        created = NOW - timedelta(hours=hours_ago)
        defaults = {
            "head_sha": SHA,
            "status": "completed",
            "updated_at": (created + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        super().add_run(rid, hours_ago, attempt, **(defaults | record))
        if filter_hidden:
            self.hidden.add(rid)

    def request(self, method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        path = url.split("api.github.com")[-1]
        if path == "/rate_limit":
            self.paths.append(path)
            return 200, json.dumps({"resources": {"core": {"remaining": self.remaining}}}).encode()
        if "/contents/" in path:
            self.paths.append(path)
            return self.markers.get(path.rsplit("ref=", 1)[1], 404), b"{}"
        if "/workflows/" in path and "status=completed" in path:
            kept = self.runs
            self.runs = [r for r in kept if r.get("status") == "completed" and r["id"] not in self.hidden]
            try:
                return super().request(method, url, token, body, accept)
            finally:
                self.runs = kept
        return super().request(method, url, token, body, accept)


def install(monkeypatch: pytest.MonkeyPatch) -> tuple[ContentsGitHub, FakeS3, FakeVerb]:
    github = ContentsGitHub()
    base = install_api(monkeypatch)
    monkeypatch.setattr("scripts.personas.telemetry_send.request", github.request)
    monkeypatch.setattr(resolve_pr, "request", github.request)
    del base
    s3, verb = FakeS3(), FakeVerb()
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    monkeypatch.setattr(ti, "make_staging_store", lambda data_path, region: s3)
    monkeypatch.setattr(ti, "make_client", lambda env, state, budget: verb)
    monkeypatch.setattr(ti, "project_ref_home", lambda root: "project")
    monkeypatch.setattr(ti, "_utcnow", lambda: NOW)
    monkeypatch.setattr("scripts.personas.telemetry_send._fetch_redirect", github.fetch_redirect)
    monkeypatch.setattr("scripts.personas.telemetry_send._fetch_body", github.fetch_body)
    return github, s3, verb


def write_cursor(path: Path, **parts: Any) -> None:
    doc = empty(NOW - timedelta(days=1)) | parts
    path.write_text(json.dumps(doc), encoding="utf-8")


def ingest(tmp_path: Path, capsys: pytest.CaptureFixture[str], *, cursor: bool = True) -> tuple[int, str]:
    path = tmp_path / "cursor.json"
    if cursor and not path.exists():
        write_cursor(path)
    code = ti.main(["--repo", REPO, "--cursor", str(path)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def load(tmp_path: Path) -> dict[str, Any]:
    return json.loads((tmp_path / "cursor.json").read_text(encoding="utf-8"))


def summary(out: str) -> dict[str, str]:
    line = next(x for x in out.splitlines() if x.startswith("PERSONA_TRANSCRIPT_INGEST "))
    return dict(p.split("=", 1) for p in line.split()[1:])


__all__ = ["SimpleNamespace", "BlobStoreUnavailableError"]
