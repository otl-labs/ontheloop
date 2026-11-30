"""Decision table for scripts/personas/placement_rerun.py over recorded runs, through a fake opener (no network)."""

from __future__ import annotations

import copy
import io
import json
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import placement_rerun

FIXTURES = Path(__file__).parent / "fixtures" / "placement_rerun"
REPO = "otl-labs/ontheloop"
SHA = "a" * 40
CLOSED_REASONS = frozenset(
    {
        "bad_input", "not_persona_verdict", "foreign_repository", "not_main", "not_workflow_run", "not_completed",
        "not_failure", "attempt_mismatch", "attempt_cap", "job_cancelled", "no_failed_job", "foreign_job",
        "first_failed_step", "credential_step_ran", "no_placement_line", "not_aws", "iface_eth0", "no_fail_line",
        "fail_set", "not_pull_request", "no_open_pr", "several_open_prs", "head_moved", "fork_head",
    }
)  # fmt: skip
FAIL = "EGRESS-SELF-CHECK FAIL"
PLACEMENT = "EGRESS-PLACEMENT"
RUN_ID = {"run_on_aws": "46456795886", "post_on_aws": "46466021597"}


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self


class Api:
    def __init__(self, record: dict[str, Any], fail: tuple[str, Exception] | None = None) -> None:
        self.record = record
        self.fail = fail
        self.posts: list[str] = []
        self.auth: set[str | None] = set()

    def __call__(self, req: urllib.request.Request) -> FakeResponse:
        url, method = req.full_url, req.get_method()
        self.auth.add(req.get_header("Authorization"))
        if method == "POST":
            self.posts.append(url)
            step, body = "rerun", b""
        elif re.search(r"/actions/runs/\d+$", url):
            step, body = "run", json.dumps(self.record["run"]).encode()
        elif re.search(r"/actions/runs/\d+/attempts/\d+/jobs\?per_page=100$", url):
            step, body = "jobs", json.dumps(self.record["jobs"]).encode()
        elif m := re.search(r"/actions/jobs/(\d+)/logs$", url):
            step, body = "log", ("\n".join(self.record["logs"][m.group(1)]) + "\n").encode()
        elif re.search(r"/commits/[0-9a-f]{40}/pulls\?per_page=100$", url):
            step, body = "pulls", json.dumps(self.record["pulls"]).encode()
        else:
            raise AssertionError(f"unexpected request {method} {url}")
        if self.fail is not None and self.fail[0] == step:
            raise self.fail[1]
        return FakeResponse(body)


def run_verb(monkeypatch: pytest.MonkeyPatch, api: Api, run_id: str = "1", attempt: str = "1", **env: str) -> int:
    values = {
        "GITHUB_API_URL": "https://api.github.com",
        "GITHUB_REPOSITORY": REPO,
        "GH_TOKEN": "token-value",
        "PLACEMENT_RUN_ID": run_id,
        "PLACEMENT_RUN_ATTEMPT": attempt,
    } | env
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(placement_rerun, "_open", api)
    return placement_rerun.main([])


def test_reruns_a_run_job_stopped_on_aws_placement(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api(load("run_on_aws"))
    assert run_verb(monkeypatch, api, RUN_ID["run_on_aws"]) == 0
    assert api.posts == [f"https://api.github.com/repos/{REPO}/actions/runs/{RUN_ID['run_on_aws']}/rerun-failed-jobs"]
    assert capsys.readouterr().out == f"PLACEMENT-RERUN outcome=requested run={RUN_ID['run_on_aws']} attempt=1 jobs=run\n"
    assert api.auth == {"Bearer token-value"}


def test_reruns_a_post_job_stopped_on_aws_placement(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api(load("post_on_aws"))
    assert run_verb(monkeypatch, api, RUN_ID["post_on_aws"]) == 0
    assert len(api.posts) == 1 and api.posts[0].endswith(f"/runs/{RUN_ID['post_on_aws']}/rerun-failed-jobs")
    assert capsys.readouterr().out == f"PLACEMENT-RERUN outcome=requested run={RUN_ID['post_on_aws']} attempt=1 jobs=post\n"


def _log(record: dict[str, Any]) -> list[str]:
    return next(iter(record["logs"].values()))


def _job(record: dict[str, Any], name: str) -> dict[str, Any]:
    return next(j for j in record["jobs"]["jobs"] if j["name"] == name)


def _step(job: dict[str, Any], name: str) -> dict[str, Any]:
    return next(s for s in job["steps"] if s["name"] == name)


def _replace_line(record: dict[str, Any], marker: str, new: str) -> None:
    log = _log(record)
    log[:] = [re.sub(r"(Z )" + re.escape(marker) + r".*$", lambda m: m.group(1) + new, line) for line in log]


def _line(marker: str, new: str) -> Callable[[dict[str, Any]], None]:
    return lambda record: _replace_line(record, marker, new)


def _set(path: tuple[str | int, ...], value: Any) -> Callable[[dict[str, Any]], None]:
    def mutate(record: dict[str, Any]) -> None:
        node: Any = record
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    return mutate


def _mutate_job(name: str, **fields: Any) -> Callable[[dict[str, Any]], None]:
    return lambda record: _job(record, name).update(fields)


def _credential_ran(record: dict[str, Any]) -> None:
    _step(_job(record, "run"), "Run the fixture persona")["conclusion"] = "success"


def _no_egress_lines(record: dict[str, Any]) -> None:
    for jid in record["logs"]:
        record["logs"][jid] = ["2026-11-30T16:00:00.0000000Z nothing to see"]


def _drop_fail_line(record: dict[str, Any]) -> None:
    log = _log(record)
    log[:] = [line for line in log if "SELF-CHECK FAIL" not in line]


def _second_pr(record: dict[str, Any]) -> None:
    record["pulls"].append(copy.deepcopy(record["pulls"][0]))


def _moved(record: dict[str, Any]) -> None:
    record["pulls"][0]["head"]["sha"] = "b" * 40


CASES: list[tuple[str, str, Callable[[dict[str, Any]], None], dict[str, str], str]] = [
    ("egress-floor-failure", "egress_floor_failure", lambda r: None, {}, "first_failed_step"),
    ("smoke-credential-failure", "smoke_credential_failure", lambda r: None, {"attempt": "2"}, "first_failed_step"),
    ("fail-set-wider", "run_on_aws", _line(FAIL, FAIL + " default_iface raw_ip_443 sudo"), {}, "fail_set"),
    ("fail-raw-ip-alone", "run_on_aws", _line(FAIL, FAIL + " raw_ip_443"), {}, "fail_set"),
    ("vendor-not-aws", "run_on_aws", _line(PLACEMENT, PLACEMENT + " vendor=Other iface=enp39s0"), {}, "not_aws"),
    ("iface-eth0", "run_on_aws", _line(PLACEMENT, PLACEMENT + " vendor=Amazon EC2 iface=eth0"), {}, "iface_eth0"),
    ("iface-empty", "run_on_aws", _line(PLACEMENT, PLACEMENT + " vendor=Amazon EC2 iface="), {}, "no_placement_line"),
    ("no-egress-lines", "run_on_aws", _no_egress_lines, {}, "no_placement_line"),
    ("placement-without-fail", "run_on_aws", _drop_fail_line, {}, "no_fail_line"),
    ("failure-without-failed-job", "run_on_aws", _mutate_job("run", conclusion="success"), {}, "no_failed_job"),
    ("credential-step-ran", "run_on_aws", _credential_ran, {}, "credential_step_ran"),
    ("cancelled-job", "run_on_aws", _mutate_job("wake", conclusion="cancelled"), {}, "job_cancelled"),
    ("timed-out-job", "run_on_aws", _mutate_job("wake", conclusion="timed_out"), {}, "job_cancelled"),
    ("failed-prepare-job", "run_on_aws", _mutate_job("prepare", conclusion="failure"), {}, "foreign_job"),
    ("attempt-3", "run_on_aws", _set(("run", "run_attempt"), 3), {"attempt": "3"}, "attempt_cap"),
    ("attempt-mismatch", "run_on_aws", lambda r: None, {"attempt": "2"}, "attempt_mismatch"),
    ("non-integer-run-id", "run_on_aws", lambda r: None, {"run_id": "12x"}, "bad_input"),
    ("moved-head", "run_on_aws", _moved, {}, "head_moved"),
    ("closed-pull-request", "run_on_aws", _set(("pulls", 0, "state"), "closed"), {}, "no_open_pr"),
    ("two-open-pull-requests", "run_on_aws", _second_pr, {}, "several_open_prs"),
    ("fork-head", "run_on_aws", _set(("pulls", 0, "head", "repo", "full_name"), "someone/fork"), {}, "fork_head"),
    ("title-off-pattern", "run_on_aws", _set(("run", "display_title"), "persona-verdict push " + SHA), {}, "not_pull_request"),
    ("foreign-workflow-path", "run_on_aws", _set(("run", "path"), ".github/workflows/other.yml"), {}, "not_persona_verdict"),
    ("other-repository", "run_on_aws", _set(("run", "repository", "full_name"), "someone/else"), {}, "foreign_repository"),
    ("head-branch-not-main", "run_on_aws", _set(("run", "head_branch"), "feature"), {}, "not_main"),
    ("event-not-workflow-run", "run_on_aws", _set(("run", "event"), "push"), {}, "not_workflow_run"),
    ("status-not-completed", "run_on_aws", _set(("run", "status"), "in_progress"), {}, "not_completed"),
    ("conclusion-success", "run_on_aws", _set(("run", "conclusion"), "success"), {}, "not_failure"),
]  # fmt: skip


@pytest.mark.parametrize(("case", "fixture", "mutate", "opts", "reason"), CASES, ids=[c[0] for c in CASES])
def test_refuses_a_failure_outside_the_placement_signature(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
    fixture: str,
    mutate: Callable[[dict[str, Any]], None],
    opts: dict[str, str],
    reason: str,
) -> None:
    record = load(fixture)
    mutate(record)
    api = Api(record)
    assert run_verb(monkeypatch, api, opts.get("run_id", "1"), opts.get("attempt", "1")) == 0
    assert api.posts == []
    assert capsys.readouterr().out == f"PLACEMENT-RERUN outcome=refused reason={reason}\n"
    assert reason in CLOSED_REASONS


def test_every_refusal_token_in_the_verb_is_in_the_closed_set() -> None:
    source = Path(placement_rerun.__file__).read_text(encoding="utf-8")
    assert set(re.findall(r'Refused\("([a-z0-9_]+)"\)', source)) == CLOSED_REASONS
    assert {c[4] for c in CASES} <= CLOSED_REASONS


class _Redirector(BaseHTTPRequestHandler):
    seen: dict[str, str | None] = {}

    def do_GET(self) -> None:
        self.seen[self.path] = self.headers.get("Authorization")
        if self.path == "/start":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/blob")  # type: ignore[attr-defined]
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"log body")

    def log_message(self, *args: Any) -> None:
        return


def test_authorization_is_not_sent_on_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    _Redirector.seen = {}
    server = HTTPServer(("127.0.0.1", 0), _Redirector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        monkeypatch.setattr(placement_rerun, "_open", opener.open)
        body = placement_rerun._call("log", "GET", f"http://127.0.0.1:{server.server_port}/start", "token-value")
    finally:
        server.shutdown()
        server.server_close()
    assert body == b"log body"
    assert _Redirector.seen == {"/start": "Bearer token-value", "/blob": None}


@pytest.mark.parametrize(
    ("step", "error", "status"),
    [
        ("run", urllib.error.HTTPError("u", 500, "api-secret-text", {}, io.BytesIO(b"api-secret-text")), 500),  # type: ignore[arg-type]
        ("jobs", urllib.error.URLError("api-secret-text"), 0),
        ("log", TimeoutError("api-secret-text"), 0),
        ("pulls", urllib.error.HTTPError("u", 404, "api-secret-text", {}, io.BytesIO(b"x")), 404),  # type: ignore[arg-type]
        ("rerun", urllib.error.HTTPError("u", 403, "api-secret-text", {}, io.BytesIO(b"x")), 403),  # type: ignore[arg-type]
    ],
)
def test_api_error_exits_1_without_api_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], step: str, error: Exception, status: int
) -> None:
    api = Api(load("run_on_aws"), fail=(step, error))
    assert run_verb(monkeypatch, api) == 1
    assert capsys.readouterr().out == f"PLACEMENT-RERUN outcome=error step={step} status={status}\n"


def test_unparseable_body_is_a_status_0_error(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(placement_rerun, "_open", lambda req: FakeResponse(b"<html>api-secret-text"))
    for key, value in {
        "GITHUB_API_URL": "https://api.github.com",
        "GITHUB_REPOSITORY": REPO,
        "GH_TOKEN": "token-value",
        "PLACEMENT_RUN_ID": "1",
        "PLACEMENT_RUN_ATTEMPT": "1",
    }.items():
        monkeypatch.setenv(key, value)
    assert placement_rerun.main([]) == 1
    assert capsys.readouterr().out == "PLACEMENT-RERUN outcome=error step=run status=0\n"


def test_refusal_prints_only_fixed_tokens(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    record = load("run_on_aws")
    record["run"]["path"] = "api-secret-text"
    record["run"]["display_title"] = "api-secret-text"
    record["jobs"]["jobs"][0]["name"] = "api-secret-text"
    assert run_verb(monkeypatch, Api(record)) == 0
    out = capsys.readouterr().out
    assert "api-secret-text" not in out and "token-value" not in out
    assert re.fullmatch(r"PLACEMENT-RERUN outcome=refused reason=[a-z_]+\n", out)
