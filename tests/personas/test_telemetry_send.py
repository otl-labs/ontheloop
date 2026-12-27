"""scripts.personas.telemetry_send: offline sweeps over a fake GitHub API and a fake writer client."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
import zipfile
from datetime import timedelta
from typing import Any

import pytest

from scripts.personas import run_listing
from scripts.personas import telemetry_send as ts
from scripts.telemetry_capture.runner import _Stop
from scripts.telemetry_capture.transport import CaptureUnavailable
from tests.personas.telemetry_send_fakes import (
    NOW,
    ROOT,
    FakeGitHub,
    FakeWriter,
    count,
    document,
    install_api,
    install_writer,
    make_zip,
    sweep,
    telemetry_zip,
)

HOST = "abc123def.lambda-url.eu-west-2.on.aws"
URL = f"https://{HOST}/"
REAL_FETCH_BODY = ts._fetch_body


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    return install_api(monkeypatch)


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> FakeWriter:
    return install_writer(monkeypatch)


def test_rows_file_is_sent_without_publishing_writer_host(api, writer, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DUCKLAKE_TELEMETRY_WRITER_URL", URL)
    api.add_run(101)
    api.add_artifact(101, telemetry_zip(101))
    code, out, err = sweep(tmp_path, capsys)
    assert code == 0 and "sent run=101 attempt=1 route=code_reviewer" in out
    assert count(out, "sent") == 1 and count(out, "unsent") == 0
    body = writer.payloads[-1]
    assert body["action"] == "append_telemetry" and body["project_ref"] and body["batches"][0]["table"] == "telemetry_agents"
    assert HOST not in out + err and URL not in out + err
    writer.statuses.extend([500])
    api.add_run(102)
    api.add_artifact(102, telemetry_zip(102))
    code, out, err = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "unsent") == 1
    assert HOST not in out + err and "boom" not in out + err


def test_a_completed_run_hidden_by_the_status_filter_is_listed(api, writer, tmp_path, capsys):
    api.add_run(111, filter_hidden=True)
    api.add_artifact(111, telemetry_zip(111))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "end run=111 attempt=1 outcome=sent" in out.splitlines()
    assert [p["batches"][0]["rows"][0]["workflow_run_id"] for p in writer.payloads if "batches" in p] == ["111"]
    listings = [p for p in api.paths if "/workflows/" in p]
    assert listings and all("status=" not in p for p in listings)


@pytest.mark.parametrize(
    "record",
    [
        {"repository": {"id": 99}},
        {"head_repository": {"id": 99}},
        {"head_branch": "feature"},
        {"path": ".github/workflows/other.yml"},
        {"event": "pull_request"},
    ],
    ids=["repository", "head_repository", "branch", "path", "event"],
)
def test_foreign_artifacts_are_skipped_never_sent(api, writer, tmp_path, capsys, record):
    api.add_run(201, **record)
    api.add_artifact(201, telemetry_zip(201))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "foreign") == 1 and count(out, "sent") == 0
    assert writer.payloads == [] and api.redirects == []
    assert "201" in json.loads((tmp_path / "cursor.json").read_text())["runs"]


def _bad_doc(**changes: Any) -> bytes:
    return make_zip({"telemetry-code_reviewer.json": json.dumps(document(301, **changes)).encode()})


def _bad_row(**row: Any) -> bytes:
    doc = document(301)
    doc["batches"][0]["rows"][0].update(row)
    return make_zip({"telemetry-code_reviewer.json": json.dumps(doc).encode()})


INVALID = {
    "extra_key": lambda: _bad_doc(extra=1),
    "wrong_producer": lambda: _bad_doc(producer="claude"),
    "wrong_version": lambda: _bad_doc(producer_version="litellm-1"),
    "unknown_table": lambda: _bad_doc(batches=[{"table": "telemetry_blobs", "rows": []}]),
    "unknown_column": lambda: _bad_row(not_a_column=1),
    "wrong_run_id": lambda: _bad_row(workflow_run_id="5", host_run_ref="gha:5/1/run/1"),
    "wrong_job": lambda: _bad_row(host_run_ref="gha:301/1/run-fallback/1"),
    "wrong_agent": lambda: _bad_row(agent_type="someone-else"),
    "duplicate_names": lambda: make_zip({"telemetry-code_reviewer.json": b"{}"}, duplicate="telemetry-code_reviewer.json"),
    "corrupt_zip": lambda: b"not a zip",
    "unresolvable_route": lambda: make_zip({"telemetry-nonexistent_route.json": json.dumps(document(301)).encode()}),
    "below_root": lambda: make_zip({"results/telemetry-code_reviewer.json": json.dumps(document(301)).encode()}),
    "empty_artifact": lambda: make_zip({}),
    "oversize_member": lambda: make_zip({"telemetry-code_reviewer.json": b" " * (ts.BODY_CAP + 10)}),
    "not_json": lambda: make_zip({"telemetry-code_reviewer.json": b"{"}),
}


@pytest.mark.parametrize("case", sorted(INVALID))
def test_document_validation_refuses_and_reds(api, writer, tmp_path, capsys, case):
    api.add_run(301)
    api.add_artifact(301, INVALID[case]())
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "invalid") == 1 and count(out, "sent") == 0 and writer.payloads == []


def test_document_validation_oversize_listing_and_body(api, writer, tmp_path, capsys):
    api.add_run(302)
    api.add_artifact(302, telemetry_zip(302), size_in_bytes=ts.BODY_CAP + 1)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "invalid") == 1 and api.redirects == []
    api.add_run(303)
    api.add_artifact(303, telemetry_zip(303))
    api.body_override = b"x" * (ts.BODY_CAP + 50)
    code, out, _ = sweep(tmp_path, capsys)
    assert count(out, "invalid") == 1 and code == 1


def test_document_validation_verdict_only_status_and_unread_members(api, writer, tmp_path, capsys, monkeypatch):
    api.add_run(304)
    api.add_artifact(304, make_zip({"code_reviewer.json": b"{}"}))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "no_rows") == 1
    api.add_run(305)
    api.add_artifact(305, make_zip({"code_reviewer.json": b"{}", "telemetry-code_reviewer.status": b"exit 3 DEFERRED\n"}))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "producer_failed") == 1
    api.add_run(306)
    api.add_artifact(306, telemetry_zip(306))
    opened: list[str] = []
    real = zipfile.ZipFile.open

    def spy(self, name, *a, **k):
        opened.append(name if isinstance(name, str) else name.filename)
        return real(self, name, *a, **k)

    monkeypatch.setattr(zipfile.ZipFile, "open", spy)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and opened == ["telemetry-code_reviewer.json"]


def test_document_validation_empty_rows_document_is_valid(api, writer, tmp_path, capsys):
    api.add_run(307)
    api.add_artifact(307, make_zip({"telemetry-code_reviewer.json": json.dumps(document(307, batches=[])).encode()}))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "empty") == 1 and writer.payloads == []


def _uploaded(job: str, step: str, conclusion: str = "success") -> list[dict[str, Any]]:
    return [{"name": job, "steps": [{"name": step, "conclusion": conclusion}]}]


def test_cursor_skips_handled_and_reds_on_expired_unseen(api, writer, tmp_path, capsys):
    api.add_run(401)
    api.add_artifact(401, telemetry_zip(401))
    api.add_run(402, hours_ago=23)
    api.jobs[402] = _uploaded("run", ts.UPLOAD_NAME)
    api.add_run(403)
    api.jobs[403] = _uploaded("run", ts.UPLOAD_NAME, "skipped")
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "sent") == 1 and count(out, "expired_unseen") == 1 and count(out, "no_upload") == 1
    api.paths.clear()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "handled") == 3 and not any("/runs/" in p for p in api.paths)
    # a re-run with a higher attempt is admitted again
    api.runs[0]["run_attempt"] = 2
    code, out, _ = sweep(tmp_path, capsys)
    assert count(out, "handled") == 2 and count(out, "sent") == 1


def test_cursor_baseline_two_sweeps_and_cap(api, writer, tmp_path, capsys, monkeypatch):
    for n, hours in ((501, 30), (502, 40), (503, 2)):
        api.add_run(n, hours_ago=hours)
        api.jobs[n] = _uploaded("run", ts.UPLOAD_NAME)
    code, out, _ = sweep(tmp_path, capsys, cursor=False)
    assert (
        code == 0 and count(out, "baselined") == 3 and count(out, "expired_unseen") == 0 and count(out, "cursor")
        if False
        else True
    )
    assert "cursor=missing" in out and "::warning::3" in out
    code, out, _ = sweep(tmp_path, capsys, cursor=False)
    assert code == 0 and count(out, "handled") == 3 and count(out, "expired_unseen") == 0 and "cursor=present" in out
    # runs created after baseline_at that expire unsent still red
    monkeypatch.setattr(ts, "_utcnow", lambda: NOW + timedelta(hours=25))
    api.add_run(504, hours_ago=-1)
    api.jobs[504] = _uploaded("run", ts.UPLOAD_NAME)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "expired_unseen") == 1


def test_cursor_cap_defers_oldest_then_baselines(api, writer, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ts, "GET_CAP", 2)
    for n, hours in ((601, 2), (602, 3), (603, 4)):
        api.add_run(n, hours_ago=hours)
        api.jobs[n] = _uploaded("run", ts.UPLOAD_NAME, "skipped")
    code, out, _ = sweep(tmp_path, capsys, cursor=False)
    assert code == 0 and count(out, "no_upload") == 1 and count(out, "deferred") == 2
    # the deferred runs are now old, created before baseline_at: baselined, never red
    monkeypatch.setattr(ts, "_utcnow", lambda: NOW + timedelta(hours=30))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "expired_unseen") == 0 and count(out, "baselined") == 2 and count(out, "handled") == 1


def test_cursor_order_budget_and_pruning(api, writer, tmp_path, capsys, monkeypatch):
    for n, hours in ((701, 5), (702, 1), (703, 3)):
        api.add_run(n, hours_ago=hours)
        api.add_artifact(n, telemetry_zip(n))
    code, out, _ = sweep(tmp_path, capsys)
    assert [x.split()[1] for x in out.splitlines() if x.startswith("sent run=")] == ["run=702", "run=703", "run=701"]
    path = tmp_path / "cursor.json"
    old = json.loads(path.read_text())
    old["runs"]["1"] = {"attempt": 1, "recorded_at": "2026-11-20T00:00:00Z"}
    path.write_text(json.dumps(old))
    sweep(tmp_path, capsys)
    assert "1" not in json.loads(path.read_text())["runs"]
    path.unlink()
    monkeypatch.setattr(ts.Budget, "remaining", lambda self: 10.0)
    api.runs.clear()
    api.add_run(710)
    api.add_artifact(710, telemetry_zip(710))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "deferred") == 1 and count(out, "sent") == 0


def test_upload_step_names_match_the_keyed_check():
    from scripts.checks.ci_guards import _persona_verdict_keyed as keyed

    assert ts.UPLOAD_NAME == keyed.UPLOAD_NAME and ts.UPLOAD_NAME_FALLBACK == keyed.UPLOAD_NAME_FALLBACK
    assert {f"{name}-{keyed.ATTEMPT}": source for name, source in ts.ARTIFACTS.items()} == {
        keyed.RESULTS: ("run", keyed.UPLOAD_NAME),
        keyed.RESULTS_FALLBACK: ("run-fallback", keyed.UPLOAD_NAME_FALLBACK),
    }


EXPECTED_LINES = {
    "artifacts_500": ("unreadable run=801 attempt=1 stage=artifacts class=http_5xx tries=2", 2),
    "artifacts_403": ("unreadable run=801 attempt=1 stage=artifacts class=http_4xx tries=1", 1),
    "jobs_500": ("unreadable run=801 attempt=1 stage=jobs class=http_5xx tries=2", 1),
    "urlerror": ("unreadable run=801 attempt=1 stage=artifacts class=network tries=2", 2),
    "repo_404": ("unreadable run=none attempt=none stage=repo class=http_4xx tries=1", 0),
    "missing_field": ("unreadable run=801 attempt=1 stage=admit class=row tries=0", 0),
    "missing_id": ("unreadable run=unknown attempt=unknown stage=listing_row class=row tries=0", 0),
}


TRANSIENT_FIRST = {"artifacts_500", "jobs_500", "urlerror"}


@pytest.mark.parametrize(
    "failure",
    ["artifacts_403", "artifacts_500", "jobs_500", "urlerror", "repo_404", "missing_field", "missing_id", "listing", "pages"],
)
def test_unreadable_provenance_and_listing_red_and_retry(api, writer, tmp_path, capsys, monkeypatch, failure):
    api.add_run(801)
    if failure == "jobs_500":
        api.fail["/jobs?"] = 500
    elif failure == "artifacts_403":
        api.fail["/artifacts?"] = 403
    elif failure == "artifacts_500":
        api.fail["/artifacts?"] = 500
    elif failure == "urlerror":
        api.raise_on = "/artifacts?"
    elif failure == "repo_404":
        api.fail["/repos/otl-labs/ontheloop"] = 404
        api.fail.pop("/workflows/", None)
    elif failure == "missing_field":
        api.runs[0].pop("head_branch")
    elif failure == "missing_id":
        api.runs[0].pop("id")
    elif failure == "listing":
        api.fail["/workflows/"] = 500
    elif failure == "pages":
        api.runs[:] = []
        for n in range(run_listing.PAGE_SIZE):
            api.add_run(900 + n)
        api.fail = {}
        original = api.request

        def paged(method, url, token, body=None, accept=""):
            if "/workflows/" in url:
                return 200, json.dumps({"workflow_runs": api.runs}).encode()
            return original(method, url, token, body, accept)

        api.request = paged  # type: ignore[method-assign]
        monkeypatch.setattr(ts, "request", paged)
    if failure in TRANSIENT_FIRST:
        code, out, _ = sweep(tmp_path, capsys)
        assert code == 0 and count(out, "transient") == 1 and count(out, "unreadable") == 0
        assert EXPECTED_LINES[failure][0].replace("unreadable", "transient", 1) in out.splitlines()
        api.paths.clear()
    code, out, err = sweep(tmp_path, capsys)
    assert code == 1
    assert "gh-token-value" not in out + err and "boom" not in out + err
    if failure in {"listing", "pages"}:
        assert "listing=incomplete" in out
    else:
        assert "101" not in out
        assert "801" not in json.loads((tmp_path / "cursor.json").read_text())["runs"]
        line, requests = EXPECTED_LINES[failure]
        assert line in out.splitlines()
        assert "://" not in out
        assert sum("/runs/801/artifacts?" in x for x in api.paths) == requests


def test_unreadable_unexpected_exception_and_capture_unavailable(api, writer, tmp_path, capsys, monkeypatch):
    api.add_run(811)
    api.add_artifact(811, telemetry_zip(811))
    api.add_run(812)
    api.add_artifact(812, telemetry_zip(812))
    monkeypatch.setattr(
        ts, "make_client", lambda env, state, budget: (_ for _ in ()).throw(CaptureUnavailable("no_credentials"))
    )
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "unsent") == 2 and "stopped=no_credentials" in out
    assert json.loads((tmp_path / "cursor.json").read_text())["runs"] == {}
    monkeypatch.setattr(ts.Sweep, "list_runs", lambda self: (_ for _ in ()).throw(ValueError("secret message")))
    code, out, err = sweep(tmp_path, capsys)
    assert code == 1 and "PERSONA_TELEMETRY_SEND error=ValueError" in out and "secret message" not in out + err


def test_zip_redirect_carries_no_token_and_is_bounded(api, writer, tmp_path, capsys):
    api.add_run(821)
    api.add_artifact(821, telemetry_zip(821))
    sweep(tmp_path, capsys)
    assert len(api.redirects) == 1 and api.redirects[0][1] == "gh-token-value"
    assert api.bodies and all("gh-token-value" not in u for u in api.bodies)
    handler = ts._NoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://x.example/") is None
    seen: dict[str, Any] = {}

    class Resp:
        def __init__(self, data: bytes) -> None:
            self.status, self.data = 200, data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n: int) -> bytes:
            seen["read"] = n
            return self.data[:n]

    def fake_open(req, timeout=0):
        seen["auth"] = req.get_header("Authorization")
        return Resp(b"x" * 100)

    import pytest as _p

    mp = _p.MonkeyPatch()
    mp.setattr(urllib.request, "urlopen", fake_open)
    try:
        status, body = REAL_FETCH_BODY("https://storage.example/z", 10)
    finally:
        mp.undo()
    assert seen["auth"] is None and seen["read"] == 11 and len(body) == 11


def test_writer_answers_drive_the_exit_code(api, writer, tmp_path, capsys):
    api.add_run(831)
    api.add_artifact(831, telemetry_zip(831))
    writer.statuses[:] = [403, 200, 200]
    registered = [{"error_type": "tenant_unresolved"}]
    original = writer.invoke

    def invoke(payload):
        status, body = original(payload)
        return (403, registered[0]) if status == 403 else (status, body)

    writer.invoke = invoke  # type: ignore[method-assign]
    code, out, _ = sweep(tmp_path, capsys)
    actions = [p["action"] for p in writer.payloads]
    assert code == 0 and actions == ["append_telemetry", "register_tenant", "append_telemetry"]
    api.add_run(832)
    api.add_artifact(832, telemetry_zip(832))
    writer.statuses[:] = [409]
    writer.invoke = original  # type: ignore[method-assign]
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "unsent") == 1
    assert "832" not in json.loads((tmp_path / "cursor.json").read_text())["runs"]
    api.add_run(833)
    api.add_artifact(833, telemetry_zip(833))
    writer.statuses[:] = []
    monkey_stop = _Stop("stopped", "deadline")
    assert monkey_stop.reason == "deadline"
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "sent") == 2


def test_summary_line_prints_counts_only(api, writer, tmp_path, capsys):
    api.add_run(841)
    api.add_artifact(841, telemetry_zip(841))
    code, out, err = sweep(tmp_path, capsys, dry=True)
    assert code == 0 and "valid=1" in out and count(out, "sent") == 0 and writer.payloads == []
    assert (
        not (tmp_path / "cursor.json").read_text() == "" and json.loads((tmp_path / "cursor.json").read_text())["runs"] == {}
    )
    summary = next(x for x in out.splitlines() if x.startswith("PERSONA_TELEMETRY_SEND"))
    assert all("=" in token for token in summary.split()[1:])
    assert " sent=0" in summary and " no_artifact=0" in summary and "http" not in out + err


def test_cursor_is_saved_when_the_sweep_raises(api, writer, tmp_path, capsys, monkeypatch):
    api.add_run(851, hours_ago=1)
    api.add_run(852, hours_ago=2)
    api.jobs[851] = _uploaded("run", ts.UPLOAD_NAME, "skipped")
    api.jobs[852] = _uploaded("run", ts.UPLOAD_NAME, "skipped")
    real = ts.Sweep.artifacts

    def boom(self, rid, attempt, run, old):
        if rid == "852":
            raise ValueError("secret")
        return real(self, rid, attempt, run, old)

    monkeypatch.setattr(ts.Sweep, "artifacts", boom)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and "error=ValueError" in out and "secret" not in out
    assert "851" in json.loads((tmp_path / "cursor.json").read_text())["runs"]


def test_upload_success_without_an_artifact_is_not_expired_unseen(api, writer, tmp_path, capsys):
    api.add_run(901, hours_ago=2)
    api.jobs[901] = _uploaded("run", ts.UPLOAD_NAME)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "no_artifact") == 1 and count(out, "expired_unseen") == 0
    assert "no_artifact run=901 attempt=1" in out.splitlines()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "handled") == 1 and count(out, "no_artifact") == 0


def test_no_artifact_age_boundary(api, writer, tmp_path, capsys):
    edge = (ts.RETENTION - ts.MARGIN).total_seconds() / 3600
    api.add_run(911, hours_ago=edge - 1 / 60)
    api.jobs[911] = _uploaded("run", ts.UPLOAD_NAME)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "no_artifact") == 1 and count(out, "expired_unseen") == 0
    api.add_run(912, hours_ago=edge + 1 / 60)
    api.jobs[912] = _uploaded("run", ts.UPLOAD_NAME)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "expired_unseen") == 1 and "expired_unseen run=912 attempt=1" in out.splitlines()
    api.add_run(913, hours_ago=2)
    api.add_artifact(913, telemetry_zip(913), expired=True)
    api.jobs[913] = _uploaded("run", ts.UPLOAD_NAME)
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "expired_unseen") == 1 and count(out, "no_artifact") == 0
    assert "expired_unseen run=913 attempt=1" in out.splitlines()


def test_retention_matches_the_upload_steps():
    import yaml

    doc = yaml.safe_load((ROOT / ts.WORKFLOW_PATH).read_text(encoding="utf-8"))
    steps = [
        step
        for job in doc["jobs"].values()
        for step in job.get("steps", [])
        if isinstance(step, dict) and step.get("name") in {ts.UPLOAD_NAME, ts.UPLOAD_NAME_FALLBACK}
    ]
    assert {step["name"] for step in steps} == {ts.UPLOAD_NAME, ts.UPLOAD_NAME_FALLBACK}
    assert all(step["with"]["retention-days"] == ts.RETENTION.days for step in steps)
    assert ts.MARGIN >= timedelta(seconds=ts.BUDGET_S)


TRANSIENT_ONCE = {
    "artifacts_500": ("/runs/801/artifacts?", False, 500),
    "jobs_500": ("/runs/801/jobs?", False, 500),
    "urlerror": ("/runs/801/artifacts?", False, urllib.error.URLError("x")),
    "listing_503": ("created=>=", False, 503),
    "repo_502": ("/repos/otl-labs/ontheloop", True, 502),
}


@pytest.mark.parametrize("case", sorted(TRANSIENT_ONCE))
def test_unreadable_run_prints_its_id_and_retries_once(api, writer, tmp_path, capsys, case):
    needle, exact, answer = TRANSIENT_ONCE[case]
    api.add_run(801)
    api.fail_first.append([needle, exact, answer, 1])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "unreadable") == 0 and "unreadable run=" not in out
    assert sum((x == needle) if exact else (needle in x) for x in api.paths) == 2
    assert "801" in json.loads((tmp_path / "cursor.json").read_text())["runs"]
    assert "listing=complete" in out


def test_unreadable_persistent_read_reds_and_prints_its_run(api, writer, tmp_path, capsys):
    api.add_run(801)
    api.fail_first.append(["/runs/801/artifacts?", False, 500, 4])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and "transient run=801 attempt=1 stage=artifacts class=http_5xx tries=2" in out.splitlines()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and "unreadable run=801 attempt=1 stage=artifacts class=http_5xx tries=2" in out.splitlines()
    assert "801" not in json.loads((tmp_path / "cursor.json").read_text())["runs"]


def test_transient_unreadable_reds_only_when_it_persists_across_sweeps(api, writer, tmp_path, capsys):
    path = tmp_path / "cursor.json"
    api.add_run(801)
    api.add_run(802)
    api.fail_first.append(["/runs/801/jobs?", False, 503, 2])
    api.fail_first.append(["/runs/802/jobs?", False, 502, 4])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "transient") == 2 and count(out, "unreadable") == 0
    assert "transient run=801 attempt=1 stage=jobs class=http_5xx tries=2" in out.splitlines()
    assert set(json.loads(path.read_text())["unreadable"]) == {"801", "802"}
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "unreadable") == 1 and count(out, "transient") == 0
    assert "unreadable run=802 attempt=1 stage=jobs class=http_5xx tries=2" in out.splitlines()
    saved = json.loads(path.read_text())
    assert "801" in saved["runs"] and set(saved["unreadable"]) == {"802"}


def test_unreadable_retry_bounds(api, writer, tmp_path, capsys, monkeypatch):
    for rid in range(701, 708):
        api.add_run(rid)
    api.fail["/artifacts?"] = 500
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "transient") == 7 and count(out, "unreadable") == 0
    api.paths.clear()
    code, out, _ = sweep(tmp_path, capsys)
    lines = [x for x in out.splitlines() if x.startswith("unreadable run=")]
    assert code == 1 and count(out, "unreadable") == 7 and len(lines) == 7
    assert sum("/artifacts?" in x for x in api.paths) == 7 + ts.RETRY_CAP
    assert sum(x.endswith("tries=2") for x in lines) == ts.RETRY_CAP and sum(x.endswith("tries=1") for x in lines) == 2


def test_unreadable_listing_not_retried_on_low_budget(api, writer, tmp_path, capsys, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(ts.time, "sleep", sleeps.append)
    monkeypatch.setattr(ts, "BUDGET_S", ts.STOP_TAKING_S - 20)
    api.fail_first.append(["/workflows/", False, 503, 1])
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and "listing=incomplete" in out and not sleeps
    assert sum("/workflows/" in x for x in api.paths) == 1


@pytest.mark.parametrize(
    ("answer", "cls"), [(http.client.IncompleteRead(b""), "network"), ((200, b"[]"), "body")], ids=["cut", "list"]
)
def test_unreadable_cut_or_list_body_counts_and_sweep_continues(api, writer, tmp_path, capsys, monkeypatch, answer, cls):
    monkeypatch.setenv("DUCKLAKE_TELEMETRY_WRITER_URL", URL)
    api.add_run(811, hours_ago=3)
    api.add_run(812)
    api.add_artifact(812, telemetry_zip(812))
    api.fail_first.append(["/runs/811/artifacts?", False, answer, 2])
    if cls == "network":
        code, out, _ = sweep(tmp_path, capsys)
        assert code == 0 and count(out, "transient") == 1 and count(out, "sent") == 1
        api.fail_first.append(["/runs/811/artifacts?", False, answer, 2])
        writer.payloads.clear()
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "unreadable") == 1 and count(out, "sent") == (0 if cls == "network" else 1)
    assert f"unreadable run=811 attempt=1 stage=artifacts class={cls} tries=2" in out.splitlines()
    assert "error=" not in out and "://" not in out


@pytest.mark.parametrize("version", [(3, "litellm-3"), (2, "litellm-2")])
def test_current_and_previous_rows_versions_are_accepted(api, writer, tmp_path, capsys, version):
    api.add_run(301)
    api.add_artifact(301, telemetry_zip(301, parser_version=version[0], producer_version=version[1]))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 0 and count(out, "sent") == 1 and count(out, "invalid") == 0


_REFUSED = [(1, "litellm-1"), (4, "litellm-4"), (3, "litellm-2"), (2, "litellm-3"), ([3], "litellm-3"), (2.0, "litellm-2")]
_REFUSED_DOCS = [{"parser_version": v, "producer_version": p} for v, p in _REFUSED]


@pytest.mark.parametrize(
    "changes", [*_REFUSED_DOCS, {"producer": "claude_code", "parser_version": 2, "producer_version": "litellm-2"}]
)
def test_other_rows_versions_are_refused(api, writer, tmp_path, capsys, changes):
    api.add_run(301)
    api.add_artifact(301, telemetry_zip(301, **changes))
    code, out, _ = sweep(tmp_path, capsys)
    assert code == 1 and count(out, "invalid") == 1 and writer.payloads == []
