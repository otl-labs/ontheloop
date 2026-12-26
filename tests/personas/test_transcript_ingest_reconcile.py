"""scripts.personas.transcript_ingest_reconcile: classing listed runs from sweep log lines."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from scripts.personas import telemetry_send_reconcile as base
from scripts.personas import transcript_ingest_reconcile as tr
from tests.personas.telemetry_send_fakes import github_runs

T0, T1 = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 2, tzinfo=UTC)


def end(rid: int, route: str, token: str) -> str:
    return f"end run={rid} attempt=1 job=run route={route} outcome={token}"


def account(rid: int, token: str, staged: int = 0) -> str:
    return f"account run={rid} attempt=1 outcome={token} staged={staged}"


LOG = "\n".join(
    [
        "end run=1 attempt=1 outcome=sent",
        end(1, "a", "held"),
        end(1, "a", "ingested"),
        end(1, "a", "held"),
        account(1, "deferred_run"),
        account(1, "accounted", 1),
        account(1, "deferred_run"),
        end(2, "a", "tenant_unresolved"),
        end(2, "a", "ingested"),
        account(2, "accounted", 1),
        end(3, "a", "tenant_unresolved"),
        end(3, "a", "deferred"),
        account(3, "accounted", 1),
        account(4, "pre_capture"),
        account(5, "no_artifact"),
        account(6, "upload_failed"),
        end(7, "a", "held"),
        account(7, "accounted", 1),
        end(8, "a", "deferred"),
        account(8, "accounted", 1),
        end(9, "a", "status_missing"),
        account(9, "red"),
        account(11, "no_upload"),
    ]
)


def test_reconcile_accounts_every_listed_run() -> None:
    assert base.END.findall(LOG) == [("1", "sent")]
    runs, routes = tr.read_tokens([LOG])
    assert runs["1"] == "accounted" and routes["1"][("run", "a")] == "ingested"
    assert routes["2"][("run", "a")] == "ingested" and routes["3"][("run", "a")] == "tenant_unresolved"
    counts, unaccounted = tr.classify(set(map(str, range(1, 13))), runs, routes)
    assert dict(counts) == {
        "delivered": 2,
        "red": 2,
        "pre_capture": 1,
        "loss_rec_5785": 1,
        "loss_rec_6128": 1,
        "held_at_close": 1,
        "deferred_at_close": 1,
        "delivered_nothing": 1,
        "unaccounted": 2,
    }
    assert unaccounted == ["10", "12"]


@pytest.mark.parametrize("fail", ["held", "deferred", "unaccounted", "too_early", "read_failed"])
def test_reconcile_fails_on_held_deferred_unaccounted_too_early_or_read_failure(monkeypatch, capsys, fail) -> None:
    logs = {
        "held": [end(1, "a", "held"), account(1, "accounted", 1)],
        "deferred": [end(1, "a", "deferred"), account(1, "accounted", 1)],
        "unaccounted": [],
        "too_early": [end(1, "a", "ingested"), account(1, "accounted", 1)],
        "read_failed": [],
    }[fail]
    monkeypatch.setattr(base, "listed_runs", lambda *a: {"1"})
    sweep_at = datetime(2026, 12, 2, 1, 0, tzinfo=UTC) if fail != "too_early" else datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    monkeypatch.setattr(tr, "sweep_logs", lambda *a: ("\n".join(logs) and ["\n".join(logs)], sweep_at))
    monkeypatch.setattr(tr, "newest_updated", lambda *a: datetime(2026, 12, 1, 23, 0, tzinfo=UTC))
    if fail == "read_failed":

        def boom(*a):
            raise base.ReadFailed

        monkeypatch.setattr(base, "listed_runs", boom)
    code = tr.reconcile("o/r", "t", T0, T1)
    out = capsys.readouterr().out
    assert code == 1
    assert {
        "held": "held_at_close=1",
        "deferred": "deferred_at_close=1",
        "unaccounted": "unaccounted run=1",
        "too_early": "error=too_early",
        "read_failed": "error=read_failed",
    }[fail] in out


def test_reconcile_passes_a_delivered_window(monkeypatch, capsys) -> None:
    monkeypatch.setattr(base, "listed_runs", lambda *a: {"1"})
    monkeypatch.setattr(
        tr,
        "sweep_logs",
        lambda *a: ([end(1, "a", "ingested") + "\n" + account(1, "accounted", 1)], datetime(2026, 12, 2, 1, 0, tzinfo=UTC)),
    )
    monkeypatch.setattr(tr, "newest_updated", lambda *a: datetime(2026, 12, 1, 23, 0, tzinfo=UTC))
    assert tr.reconcile("o/r", "t", T0, T1) == 0
    assert "delivered=1" in capsys.readouterr().out


def test_reconcile_lists_runs_the_status_filter_hides(monkeypatch) -> None:
    paths: list[str] = []

    def row(rid: int, status: str, **extra) -> dict:
        return {
            "id": rid,
            "status": status,
            "created_at": "2026-12-01T10:00:00Z",
            "updated_at": "2026-12-01T10:30:00Z",
            "head_branch": "main",
            "path": base.ts.WORKFLOW_PATH,
            "event": "workflow_run",
            "repository": {"id": 7},
            "head_repository": {"id": 7},
        } | extra

    def request(method, url, token, body=None, accept=""):
        paths.append(url)
        if "/jobs?" in url:
            return 200, json.dumps({"total_count": 0, "jobs": []}).encode()
        if "/runs?" in url:
            rows = [row(1, "completed"), row(2, "in_progress")]
            return 200, json.dumps({"total_count": 2, "workflow_runs": rows if "page=1" in url else []}).encode()
        return 200, b'{"id": 7}'

    monkeypatch.setattr(base, "request", request)
    assert base.listed_runs("o/r", "t", T0, T1) == {"1"}
    assert tr.newest_updated("o/r", "t", T0, T1) == datetime(2026, 12, 1, 10, 30, tzinfo=UTC)
    monkeypatch.setattr(base, "_job_log", lambda *a: "")
    logs, newest = tr.sweep_logs("o/r", "t", T0)
    assert newest == datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    assert [p for p in paths if "/runs?" in p] and all("status=" not in p for p in paths)


def test_newest_update_past_one_thousand_runs_is_seen(monkeypatch) -> None:
    rerun = datetime(2026, 12, 2, 5, 0, tzinfo=UTC)
    rows = [
        {
            "id": rid,
            "status": "completed",
            "created_at": f"{T1 - timedelta(seconds=72 * rid):%Y-%m-%dT%H:%M:%SZ}",
            "updated_at": f"{rerun if rid == 1200 else T1:%Y-%m-%dT%H:%M:%SZ}",
            "head_branch": "main",
            "path": base.ts.WORKFLOW_PATH,
            "event": "workflow_run",
            "repository": {"id": 7},
            "head_repository": {"id": 7},
        }
        for rid in range(1, 1201)
    ]
    monkeypatch.setattr(base, "request", github_runs(rows))
    assert tr.newest_updated("o/r", "t", T0, T1) == rerun
