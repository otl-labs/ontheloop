"""scripts.personas.telemetry_send_reconcile: offline reconcile over fakes for the listing, the reader and job logs."""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import Message
from typing import Any

import pytest

from scripts.personas import telemetry_send_reconcile as rec
from tests.personas.telemetry_send_fakes import github_runs, ts

T0 = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
T1 = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
STAMP = "2026-11-27T12:00:00Z"


class Fake:
    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []
        self.logs: list[str] = []
        self.sweep_status: dict[int, str] = {}
        self.fail: str | None = None
        self.total_extra = 0
        self.roots: list[str] = []
        self.big = False
        self.paths: list[str] = []
        self.direct = False
        self.location = "https://logs.example/"

    def run(self, rid: int, **record: Any) -> None:
        base = {
            "id": rid,
            "status": "completed",
            "created_at": STAMP,
            "head_branch": "main",
            "path": ts.WORKFLOW_PATH,
            "event": "workflow_run",
            "repository": {"id": 7},
            "head_repository": {"id": 7},
        }
        self.runs.append(base | record)

    def request(self, method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        self.paths.append(url)
        if self.fail and self.fail in url:
            return 502, b"{}"
        if "persona-verdict.yml/runs" in url:
            n = len(self.runs)
            page = self.runs if "page=1" in url else []
            return 200, json.dumps({"total_count": n + self.total_extra, "workflow_runs": page}).encode()
        if "persona-telemetry-send.yml/runs" in url:
            sweeps = [
                {
                    "id": 5000 + i,
                    "status": self.sweep_status.get(i, "completed"),
                    "created_at": f"2026-11-27T{11 + i:02d}:00:00Z",
                }
                for i in range(len(self.logs))
            ]
            return 200, json.dumps({"total_count": len(sweeps), "workflow_runs": sweeps if "page=1" in url else []}).encode()
        if "/jobs?" in url:
            i = int(url.split("/runs/")[1].split("/")[0]) - 5000
            return 200, json.dumps({"total_count": 1, "jobs": [{"id": 9000 + i, "started_at": STAMP}]}).encode()
        return 200, json.dumps({"id": 7}).encode()

    def log_get(self, url: str, token: str, cap: int) -> tuple[int, str | None, bytes]:
        job = url.split("/jobs/")[1].split("/")[0]
        if self.direct:
            status, body = self.body(f"https://direct.example/{job}", cap)
            return status, None, body
        return 302, f"{self.location}{job}", b""

    def body(self, url: str, cap: int) -> tuple[int, bytes]:
        text = self.logs[int(url.rsplit("/", 1)[1]) - 9000]
        return 200, (text.encode() + (b"x" * (cap + 1) if self.big else b""))[: cap + 1]


class Reader:
    def __init__(self, fake: Fake) -> None:
        self.fake = fake

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        if self.fake.fail == "reader":
            raise OSError("boom")
        return (
            [{"host_run_ref": f"gha:{rid}/1/run/1"} for rid in self.fake.roots] if params["day_from"] == "2026-11-27" else []
        )


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    f = Fake()
    monkeypatch.setattr(rec, "request", f.request)
    monkeypatch.setattr(rec, "_log_get", f.log_get)
    monkeypatch.setattr(rec.ts, "_fetch_body", f.body)
    return f


def _log(*pairs: tuple[int, str]) -> str:
    return "\n".join(f"2026-11-27T11:00:00.0000000Z end run={rid} attempt=1 outcome={tok}" for rid, tok in pairs)


def _run(fake: Fake, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = rec.reconcile("otl-labs/ontheloop", "tok", T0, T1, Reader(fake))
    return code, capsys.readouterr().out


def test_reconcile_accounts_every_listed_run(fake, capsys):
    tokens = [
        (1, "sent"),
        (2, "no_upload"),
        (3, "empty"),
        (4, "upload_failed"),
        (5, "no_rows"),
        (6, "no_artifact"),
        (7, "baselined"),
        (8, "unreadable"),
        (9, "invalid"),
    ]
    for rid, _ in tokens:
        fake.run(rid)
    fake.run(10)
    fake.roots = ["1", "10"]
    fake.logs = [_log(*tokens)]
    code, out = _run(fake, capsys)
    assert code == 0
    line = next(x for x in out.splitlines() if x.startswith("PERSONA_TELEMETRY_RECONCILE window="))
    for field in (
        "listed=10",
        "delivered=2",
        "delivered_nothing=2",
        "loss_rec_6128=2",
        "loss_rec_5785=1",
        "loss_rec_6124=1",
        "red=2",
    ):
        assert field in line.split()
    assert "unaccounted=0" in line and "://" not in out and "tok" not in out.split()


def test_reconcile_fails_on_open_or_missing_runs(fake, capsys):
    for rid in (1, 2, 3, 4, 5):
        fake.run(rid)
    fake.roots = []
    fake.logs = [_log((1, "deferred"), (2, "transient"), (3, "sent"), (4, "foreign"))]
    code, out = _run(fake, capsys)
    assert code == 1
    line = next(x for x in out.splitlines() if x.startswith("PERSONA_TELEMETRY_RECONCILE window="))
    for field in ("deferred_at_close=1", "transient_at_close=1", "sent_missing=1", "foreign_listed=1", "unaccounted=1"):
        assert field in line.split()
    assert "unaccounted run=5" in out.splitlines()


def test_reconcile_admit_filter_and_last_token_wins(fake, capsys):
    fake.run(1)
    fake.run(2, head_branch="feature")
    fake.run(3, repository={"id": 99})
    fake.run(4, created_at="2026-11-29T00:00:00Z")
    fake.roots = ["1"]
    fake.logs = [_log((1, "deferred")), _log((1, "sent"))]
    code, out = _run(fake, capsys)
    assert code == 0 and "listed=1" in out.split()
    assert "deferred_at_close=0" in out and "delivered=1" in out


def test_last_tokens_keeps_completed_sweeps_without_the_status_filter(fake):
    fake.logs = [_log((1, "sent")), _log((1, "deferred"), (2, "sent"))]
    fake.sweep_status = {1: "in_progress"}
    assert rec.last_tokens("otl-labs/ontheloop", "tok", T0) == {"1": "sent"}
    listings = [p for p in fake.paths if "persona-telemetry-send.yml/runs" in p]
    assert listings and all("status=" not in p and "branch=main" in p for p in listings)
    assert not [p for p in fake.paths if "/runs/5001/" in p]


def test_job_log_accepts_direct_200_body(fake, capsys):
    fake.run(1)
    fake.run(2)
    fake.roots = ["1"]
    fake.direct = True
    fake.logs = [_log((1, "sent"), (2, "no_upload"))]
    code, out = _run(fake, capsys)
    assert code == 0 and "error=read_failed" not in out
    line = next(x for x in out.splitlines() if x.startswith("PERSONA_TELEMETRY_RECONCILE window="))
    assert {"delivered=1", "delivered_nothing=1", "unaccounted=0"} <= set(line.split())


@pytest.mark.parametrize(
    "failure",
    ["jobs", "reader", "/repos/otl-labs/ontheloop/actions/workflows/persona-verdict", "short", "big", "direct_big", "http"],
)
def test_reconcile_read_failure_is_red(fake, capsys, failure):
    fake.run(1)
    fake.roots = ["1"]
    fake.logs = [_log((1, "sent"))]
    if failure == "short":
        fake.total_extra = 1
    elif failure in ("big", "direct_big"):
        fake.big, fake.direct = True, failure == "direct_big"
    elif failure == "http":
        fake.location = "http://logs.example/"
    else:
        fake.fail = failure
    code, out = _run(fake, capsys)
    assert code == 1 and "error=read_failed" in out
    assert "://" not in out and "boom" not in out


class _Opener:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome

    def open(self, req: Any, timeout: int) -> Any:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Resp(io.BytesIO):
    status = 200


def test_log_get_reads_a_capped_200_body_and_returns_a_302_location(monkeypatch):
    monkeypatch.setattr(rec.urllib.request, "build_opener", lambda *_: _Opener(_Resp(b"abcdef")))
    assert rec._log_get("https://api.github.com/x", "tok", 2) == (200, None, b"abc")
    moved = urllib.error.HTTPError("https://api.github.com/x", 302, "Found", Message(), None)
    moved.headers["Location"] = "https://logs.example/1"
    monkeypatch.setattr(rec.urllib.request, "build_opener", lambda *_: _Opener(moved))
    assert rec._log_get("https://api.github.com/x", "tok", 2) == (302, "https://logs.example/1", b"")


def test_listed_runs_keeps_completed_rows_without_the_status_filter(fake) -> None:
    fake.run(1, status="completed")
    fake.run(2, status="in_progress")
    assert rec.listed_runs("otl-labs/ontheloop", "tok", T0, T1) == {"1"}
    assert [p for p in fake.paths if "persona-verdict.yml/runs" in p] and all("status=" not in p for p in fake.paths)


@pytest.mark.parametrize("count", [1000, 1064])
def test_a_listing_past_the_search_cap_is_a_failed_read(monkeypatch, capsys, count) -> None:
    fake = Fake()
    for rid in range(1, count + 1):
        fake.run(rid)
    monkeypatch.setattr(rec, "request", github_runs(fake.runs))
    with pytest.raises(rec.ReadFailed):
        rec.listed_runs("otl-labs/ontheloop", "tok", T0, T1)
    code, out = _run(fake, capsys)
    assert code == 1 and "error=read_failed" in out


def test_window_over_one_thousand_runs_is_listed_in_full(monkeypatch) -> None:
    fake = Fake()
    for rid in range(1, 1201):
        fake.run(rid, created_at=(T1 - timedelta(seconds=72 * rid)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    fake.run(1201, created_at="2026-11-28T10:00:00Z")
    monkeypatch.setattr(rec, "request", github_runs(fake.runs))
    assert rec.listed_runs("otl-labs/ontheloop", "tok", T0, T1) == {str(rid) for rid in range(1, 1201)}
    rows = [r["id"] for r in rec.window_rows("otl-labs/ontheloop", "tok", T0, T1)]
    assert sorted(rows) == list(range(1, 1202))
