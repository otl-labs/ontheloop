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


def _jobs(run: str = "completed", fallback: str | None = "completed") -> list[dict]:
    steps = [{"name": ts.UPLOAD_NAME, "conclusion": "success"}]
    rows = [{"name": "run", "status": run, "steps": steps}, {"name": "post", "status": "waiting"}]
    return rows + ([{"name": "run-fallback", "status": fallback}] if fallback else [])


def test_a_stalled_run_is_sent_once_its_upload_jobs_finish(api, writer, tmp_path, capsys):
    api.add_run(601, hours_ago=7, status="waiting")
    api.add_artifact(601, telemetry_zip(601))
    api.jobs[601] = _jobs()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "end run=601 attempt=1 outcome=sent" in out.splitlines()
    assert json.loads((tmp_path / "cursor.json").read_text())["runs"]["601"]["attempt"] == 1
    api.runs[0]["status"] = "completed"
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "sent") == 0 and count(out, "handled") == 1


@pytest.mark.parametrize("jobs", [_jobs(run="in_progress", fallback=None), _jobs(fallback="queued"), _jobs(fallback=None), []])
def test_a_stalled_run_with_an_unfinished_upload_job_is_not_recorded(api, writer, tmp_path, capsys, jobs):
    api.add_run(602, hours_ago=7, status="in_progress")
    api.add_artifact(602, telemetry_zip(602))
    api.jobs[602] = jobs
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "run=602" not in out and writer.payloads == []
    assert [p for p in api.paths if "/runs/602/" in p] == ["/repos/otl-labs/ontheloop/actions/runs/602/jobs?per_page=100"]
    assert json.loads((tmp_path / "cursor.json").read_text())["runs"] == {}
    api.jobs[602] = _jobs()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "end run=602 attempt=1 outcome=sent" in out.splitlines()


@pytest.mark.parametrize(("hours_ago", "reads"), [(6, False), (6.01, True)])
def test_an_unfinished_run_is_read_only_past_settle(api, writer, tmp_path, capsys, hours_ago, reads):
    api.add_run(603, hours_ago=hours_ago, status="waiting")
    api.add_artifact(603, telemetry_zip(603))
    api.jobs[603] = _jobs()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "sent") == int(reads)
    assert bool([p for p in api.paths if "/runs/603/" in p]) == reads


def test_a_stalled_runs_first_transient_fault_does_not_red(api, writer, tmp_path, capsys):
    api.add_run(604, hours_ago=7, status="waiting")
    api.add_artifact(604, telemetry_zip(604))
    api.jobs[604] = _jobs()
    api.fail_first.append(["/runs/604/jobs?", False, 500, 2])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "transient") == 1 and "stage=unlisted" not in out
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "end run=604 attempt=1 outcome=sent" in out.splitlines()


def test_an_old_unfinished_run_is_not_baselined(api, writer, tmp_path, capsys):
    api.add_run(605, hours_ago=30, status="waiting")
    api.jobs[605] = _jobs()
    code, out, _ = sweep(tmp_path, capsys, cursor=False)
    assert code == 0 and count(out, "baselined") == 0 and "run=605" not in out
    assert not [p for p in api.paths if "/runs/605/" in p]
    assert json.loads((tmp_path / "cursor.json").read_text())["runs"] == {}
    api.runs[0]["status"] = "completed"
    code, out, _ = sweep(tmp_path, capsys, cursor=False)
    assert code == 0 and "end run=605 attempt=1 outcome=baselined" in out.splitlines()


def test_a_stalled_run_with_an_open_streak_and_an_open_upload_job_still_reds(api, writer, tmp_path, capsys):
    api.add_run(606, hours_ago=7, status="waiting")
    api.jobs[606] = _jobs(fallback="queued")
    api.fail_first.append(["/runs/606/jobs?", False, 500, 2])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "transient") == 1
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and "stage=unlisted" in out
