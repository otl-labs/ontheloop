"""scripts.personas.telemetry_send: runs the listing returns before they complete (rec-6226)."""

from __future__ import annotations

import json

import pytest

from scripts.personas import telemetry_send as ts
from tests.personas.telemetry_send_fakes import (
    FakeGitHub,
    FakeWriter,
    count,
    install_api,
    install_writer,
    sweep,
    telemetry_zip,
)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    return install_api(monkeypatch)


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> FakeWriter:
    return install_writer(monkeypatch)


def test_an_unfinished_run_is_skipped_until_it_completes(api, writer, tmp_path, capsys):
    api.add_run(501, status="in_progress")
    api.add_artifact(501, telemetry_zip(501))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "runs") == 1 and "run=501" not in out
    assert not [p for p in api.paths if "/runs/501/" in p] and writer.payloads == []
    assert json.loads((tmp_path / "cursor.json").read_text())["runs"] == {}
    summary = next(x for x in out.splitlines() if x.startswith("PERSONA_TELEMETRY_SEND runs="))
    assert [p for p in summary.split()[2:] if p.split("=")[1].isdigit() and int(p.split("=")[1])] == []
    api.runs[0]["status"] = "completed"
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "end run=501 attempt=1 outcome=sent" in out.splitlines()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "sent") == 0 and count(out, "handled") == 1


def test_an_unfinished_run_with_an_open_streak_still_reds(api, writer, tmp_path, capsys):
    api.add_run(502)
    api.fail_first.append(["/runs/502/artifacts?", False, 500, 2])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "transient") == 1
    api.runs[0] |= {"status": "in_progress", "run_attempt": 2}
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and "unreadable run=502 attempt=1 stage=unlisted class=streak tries=0" in out.splitlines()


def test_the_fake_filters_only_a_status_filtered_listing(api):
    api.add_run(503, status="in_progress")
    api.add_run(504, filter_hidden=True)
    api.add_run(505)
    path = f"/repos/o/r/actions/workflows/{ts.WORKFLOW}/runs?created=>=2000-01-01T00:00:00Z&per_page=100&page=1"

    def listed(query: str) -> list[int]:
        return sorted(r["id"] for r in json.loads(api.request("GET", path + query, "tok")[1])["workflow_runs"])

    assert listed("") == [503, 504, 505]
    assert listed("&status=completed") == [505]
