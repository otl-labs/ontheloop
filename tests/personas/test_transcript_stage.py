"""transcript_stage: persona-record's entry point and the transcript stage (rec-6085)."""

from __future__ import annotations

import io
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import execute, keyed_run, transcript_stage
from src.telemetry import staging
from src.turn_capture import litellm_transcripts as lt

ROOT = Path(__file__).resolve().parents[2]
ROUTE = "canary_persona"
SHA = "a" * 40
GOOD = {"change_id": "o/r#1", "head_sha": SHA, "plan": "", "notes": "BLOCKING: x", "fixture_guidance": ""}
GOLDEN = ROOT / "tests/fixtures/turn_capture/golden/litellm/tool_round_with_repair.json"
ENV = {
    "GITHUB_RUN_ID": "77",
    "GITHUB_RUN_ATTEMPT": "2",
    "GITHUB_REPOSITORY": "o/r",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_SHA": SHA,
    "GITHUB_JOB": "run",
    "PERSONA_AWS_REGION": "xx-test-1",
}
MARKER = "LEAK-MARKER-9f3"
KEY = "transcript-staging/persona-verdict/v1/77/2/run/canary_persona.json"


class Put:
    def __init__(self, token: str = "staged") -> None:
        self.token, self.calls = token, []

    def __call__(self, env: Any, region: str, bucket: str, key: str, body: bytes, policy: str) -> str:
        self.calls.append({"region": region, "bucket": bucket, "key": key, "body": body, "policy": policy})
        return self.token


def _case() -> dict[str, Any]:
    files = json.loads(GOLDEN.read_text(encoding="utf-8"))["files"]
    return {"events": json.loads(files["events.json"]), "content": files["content.jsonl"], "host_run": files["host-run.json"]}


def _work(tmp_path: Path, routes: list[str] | None = None) -> Path:
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": routes or [ROUTE], "plan_paths": []}))
    (work / "prepared" / f"input-{ROUTE}.json").write_text(json.dumps(GOOD))
    return work


@pytest.fixture(autouse=True)
def _stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keyed_run, "project_ref", lambda root: "ref")
    monkeypatch.setattr(keyed_run, "checked_out_sha", lambda root: "c" * 40)
    monkeypatch.setattr(keyed_run.telemetry_rows, "main", lambda argv: 0)
    monkeypatch.setattr(keyed_run, "assume_role", lambda env, policy=None: {"policy": policy})


def _result(case: dict[str, Any], **over: Any) -> dict[str, Any]:
    base = {
        "exit_code": 0,
        "timed_out": False,
        "stdout": "{}",
        "events": case["events"],
        "content": case["content"],
        "content_status": "ok",
    }
    return {**base, **over}


def _status(work: Path) -> str:
    return (work / "results" / f"transcript-{ROUTE}.status").read_text(encoding="utf-8").strip()


def _stage(tmp_path: Path, put: Put, **over: Any) -> tuple[Path, str]:
    case = _case()
    work = _work(tmp_path)
    transcript_stage.stage(ENV, work, ROOT, _result(case, **over), put)
    return work, _status(work)


def test_stage_puts_the_envelope_under_the_scoped_key(tmp_path: Path) -> None:
    put = Put()
    work, status = _stage(tmp_path, put)
    assert status == "staged" and staging.parse_status(status).kind == staging.STAGED
    (call,) = put.calls
    assert call["key"] == KEY == staging.staging_key("77", 2, "run", ROUTE) and call["region"] == "xx-test-1"
    doc = json.loads(call["body"])
    assert set(doc) == {"producer", "producer_version", "parser_version", "batches", "diagnostics"}
    assert [b["table"] for b in doc["batches"]] == ["telemetry_transcripts"] and doc["batches"][0]["rows"]
    assert doc["producer"] == "litellm" and b" " not in call["body"][:20]


def test_session_policy_names_only_put_object_on_the_key_arn(tmp_path: Path) -> None:
    put = Put()
    _stage(tmp_path, put)
    policy = json.loads(put.calls[0]["policy"])
    (statement,) = policy["Statement"]
    assert statement["Effect"] == "Allow" and statement["Action"] == "s3:PutObject"
    assert statement["Resource"] == f"arn:aws:s3:::{put.calls[0]['bucket']}/{KEY}"


@pytest.mark.parametrize("token", ["denied", "network", "timeout", "error"])
def test_put_failures_write_their_failed_class(tmp_path: Path, token: str) -> None:
    _, status = _stage(tmp_path, Put(token))
    assert status == f"failed {token}" and staging.parse_status(status).kind == "failed"


def test_assume_failure_writes_failed_assume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(env: Any, policy: str | None = None) -> dict[str, str]:
        raise keyed_run.Refusal("assume")

    monkeypatch.setattr(keyed_run, "assume_role", refuse)
    work = _work(tmp_path)
    transcript_stage.stage(ENV, work, ROOT, _result(_case()), keyed_run.stage_put)
    assert _status(work) == "failed assume"


def test_body_cap_puts_nothing_and_is_skipped_body_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probe = Put()
    _stage(tmp_path / "a", probe)
    size = len(probe.calls[0]["body"])
    monkeypatch.setattr(staging, "BODY_CAP_BYTES", size - 1)
    over = Put()
    assert _stage(tmp_path / "b", over)[1] == "skipped body_cap" and not over.calls
    monkeypatch.setattr(staging, "BODY_CAP_BYTES", size)
    assert _stage(tmp_path / "c", Put())[1] == "staged"


@pytest.mark.aws
def test_request_host_is_the_egress_row_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import boto3
    from botocore.awsrequest import AWSResponse

    seen: list[Any] = []

    class Raw:
        def stream(self, *a: Any, **k: Any) -> Any:
            return iter(())

        def read(self, *a: Any, **k: Any) -> bytes:
            return b""

    def handler(request: Any, **kwargs: Any) -> AWSResponse:
        seen.append(request)
        return AWSResponse(request.url, 200, {}, Raw())

    def session(creds: Any, region: str) -> boto3.Session:
        real = boto3.Session(aws_access_key_id="AKIAFAKEFAKEFAKE", aws_secret_access_key="x", aws_session_token="t")
        make = real.client

        def client(*a: Any, **k: Any) -> Any:
            built = make(*a, **k)
            built.meta.events.register("before-send.s3.PutObject", handler)
            return built

        real.client = client  # type: ignore[method-assign]
        return real

    monkeypatch.setattr(keyed_run, "_session", session)
    work = _work(tmp_path)
    transcript_stage.stage(ENV, work, ROOT, _result(_case()), keyed_run.stage_put)
    assert _status(work) == "staged" and len(seen) == 1
    tf = (ROOT / "terraform/personal/account_names.tf").read_text(encoding="utf-8")
    bucket = re.search(r'data_lake_bucket_name\s*=\s*"([^"$]+)\$\{local\.name_suffix\}"', tf)
    assert bucket is not None
    row = next(h for h in _egress_rows() if h.startswith("{data_lake_bucket}"))
    host = row.replace("{data_lake_bucket}", bucket.group(1)).replace("{aws_region}", "xx-test-1").rsplit(":", 1)[0]
    assert seen[0].url.split("/")[2] == host
    assert seen[0].headers["If-None-Match"] in ("*", b"*")


def _egress_rows() -> list[str]:
    doc = yaml.safe_load((ROOT / "config/persona_verdict_egress.yaml").read_text(encoding="utf-8"))
    return doc["jobs"][".github/workflows/persona-verdict.yml"]["run"]


def _lossy(kind: str) -> dict[str, Any]:
    case = _case()
    lines = case["content"].splitlines()
    if kind == "content_log_short":
        case["content"] = "\n".join(lines[:2]) + "\n"
    elif kind == "content_seq_gap":
        case["content"] = "\n".join(lines[:1] + lines[2:]) + "\n"
    elif kind == "content_unreadable_line":
        case["content"] += "not json\n"
    elif kind == "content_turn_unmapped":
        bad = json.loads(lines[0])
        bad["turn"] = 99
        case["content"] += json.dumps(bad) + "\n"
    elif kind == "system_hash_mismatch":
        case["events"]["header"]["rendered_prompt_sha256"] = "f" * 64
    return case


@pytest.mark.parametrize(
    "kind",
    ["content_log_short", "content_seq_gap", "content_unreadable_line", "content_turn_unmapped", "system_hash_mismatch"],
)
def test_loss_classes_put_nothing_and_are_red(tmp_path: Path, kind: str) -> None:
    case = _lossy(kind)
    put, work = Put(), _work(tmp_path)
    transcript_stage.stage(ENV, work, ROOT, _result(case), put)
    assert _status(work) == "failed error" and not put.calls


def test_assistant_turn_unmapped_is_red(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lt, "map_transcripts", lambda *a: lt.Transcripts([], Counter({"assistant_turn_unmapped": 1})))
    put = Put()
    assert _stage(tmp_path, put)[1] == "failed error" and not put.calls


def test_tool_arguments_not_json_still_stages(tmp_path: Path) -> None:
    case = _case()
    call = case["events"]["turns"][0]["message"]["tool_calls"][0]
    call["function"]["arguments"] = "{not json"
    put, work = Put(), _work(tmp_path)
    transcript_stage.stage(ENV, work, ROOT, _result(case), put)
    assert _status(work) == "staged" and json.loads(put.calls[0]["body"])["diagnostics"]["tool_arguments_not_json"] == 1


def test_partial_transcript_puts_nothing_and_is_red(tmp_path: Path) -> None:
    case = _case()
    cases: list[dict[str, Any] | None] = [
        _result(case, content=None, content_status="oversize_or_unreadable"),
        _result(case, content=None, content_status="absent"),
        _result(case, events=None),
        _result(case, events=[1]),
        _result(case, events={**case["events"], "turns": []}),
        None,
    ]
    for n, result in enumerate(cases):
        put, work = Put(), _work(tmp_path / str(n))
        transcript_stage.stage(ENV, work, ROOT, result, put)
        assert _status(work) == "failed error" and not put.calls, n


def test_no_model_call_and_no_content_line_is_no_events(tmp_path: Path) -> None:
    case = _case()
    stopped = {**case["events"], "turns": []}
    for n, over in enumerate(({"content": None, "content_status": "absent"}, {"content": "", "content_status": "ok"})):
        put, work = Put(), _work(tmp_path / str(n))
        transcript_stage.stage(ENV, work, ROOT, _result(case, events=stopped, **over), put)
        assert _status(work) == "skipped no_events" and not put.calls


def test_unresolvable_agent_is_skipped_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(execute, "registry_key", lambda root, route: None)
    put = Put()
    assert _stage(tmp_path, put)[1] == "skipped refused" and not put.calls


def test_deferred_sidecar_is_skipped_deferred(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(keyed_run, "project_ref", lambda root: None)
    put = Put()
    assert _stage(tmp_path, put)[1] == "skipped deferred" and not put.calls


def test_multi_route_and_failure_file_stage_nothing(tmp_path: Path) -> None:
    put = Put()
    work = _work(tmp_path / "m", routes=[ROUTE, "decision_scout"])
    transcript_stage.stage(ENV, work, ROOT, _result(_case()), put)
    assert [_status_for(work, r) for r in (ROUTE, "decision_scout")] == ["skipped no_events"] * 2
    work = _work(tmp_path / "f")
    (work / "prepared" / f"failure-{ROUTE}.json").write_text("{}")
    transcript_stage.stage(ENV, work, ROOT, _result(_case()), put)
    assert _status(work) == "skipped no_events" and not put.calls


def _status_for(work: Path, route: str) -> str:
    return (work / "results" / f"transcript-{route}.status").read_text(encoding="utf-8").strip()


def test_planted_marker_reaches_no_result_file_and_no_stderr(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    case = _case()
    case["content"] = case["content"].replace("go", MARKER)
    case["events"]["turns"][1]["message"]["content"] = MARKER
    put, work = Put(), _work(tmp_path)
    transcript_stage.stage(ENV, work, ROOT, _result(case), put)
    assert MARKER.encode() in put.calls[0]["body"]
    assert all(MARKER not in p.read_text() for p in (work / "results").rglob("*") if p.is_file())
    out = capfd.readouterr()
    assert MARKER not in out.out + out.err


def _record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: dict[str, Any], stage: Any
) -> tuple[int, dict[str, bytes]]:
    work = _work(tmp_path)
    out = tmp_path / "gh_output"
    out.write_text("")
    env = {**ENV, "GITHUB_OUTPUT": str(out)}
    monkeypatch.chdir(work)
    monkeypatch.setattr(keyed_run.os, "environ", env)
    monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(json.dumps(result).encode())})())
    monkeypatch.setattr(transcript_stage, "stage", stage)
    code = transcript_stage.record_main()
    files = {
        p.name: p.read_bytes() for p in (work / "results").rglob("*") if p.is_file() and not p.name.startswith("transcript-")
    }
    return code, {**files, "GITHUB_OUTPUT": out.read_bytes()}


def test_stage_failure_never_changes_the_verdict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _case()
    result = _result(case)
    real_stage = transcript_stage.stage
    base = _record(tmp_path / "base", monkeypatch, result, lambda *a, **k: None)
    assert base[0] == 0 and base[1][f"{ROUTE}.json"]

    def boom(*a: Any, **k: Any) -> None:
        raise RuntimeError(MARKER)

    def sleepy(*a: Any, **k: Any) -> str:
        time.sleep(5)
        return "staged"

    scenarios: list[tuple[str, dict[str, Any], Any]] = [
        ("raises", result, boom),
        ("staged", result, lambda *a, **k: real_stage(*a, put=Put(), **k)),
        ("absent", {**result, "content": None, "content_status": "absent"}, lambda *a, **k: real_stage(*a, put=Put(), **k)),
        ("wall", result, lambda *a, **k: real_stage(*a, put=sleepy, **k)),
    ]
    monkeypatch.setattr(transcript_stage, "WALL_SECONDS", 1)
    for name, res, stage in scenarios:
        got = _record(tmp_path / name, monkeypatch, res, stage)
        want = base if res is result else _record(tmp_path / f"{name}-base", monkeypatch, res, lambda *a, **k: None)
        assert got == want, name


def test_a_broken_stage_dependency_writes_the_fallback_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert transcript_stage.FALLBACK_LINE == staging.format_status("failed", "error")
    import src.telemetry

    monkeypatch.delattr(src.telemetry, "staging")
    monkeypatch.setitem(sys.modules, "src.telemetry.staging", None)
    work = _work(tmp_path)
    transcript_stage.stage(ENV, work, ROOT, _result(_case()), Put())
    assert (work / "results" / f"transcript-{ROUTE}.status").read_text().strip() == "failed error"
    monkeypatch.undo()
    import src.turn_capture

    monkeypatch.delattr(src.turn_capture, "litellm_transcripts")
    monkeypatch.setitem(sys.modules, "src.turn_capture.litellm_transcripts", None)
    work2 = _work(tmp_path / "two")
    transcript_stage.stage(ENV, work2, ROOT, _result(_case()), Put())
    assert _status(work2) == "failed error"
    assert staging.status_name(ROUTE) == f"transcript-{ROUTE}.status"


def test_record_reads_large_result_and_records_content_status_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.personas import egress_launcher

    assert transcript_stage.MAX_STDIN >= (
        4 * egress_launcher.MAX_RESULT + 6 * egress_launcher.MAX_RESULT + egress_launcher.MAX_CONTENT_ENCODED + 4 * 1024 * 1024
    )
    work = _work(tmp_path)
    monkeypatch.setattr(keyed_run, "_telemetry", lambda *a: None)
    monkeypatch.chdir(work)
    payload = "PRIVATE-BODY-" + "x" * (40 * 1024 * 1024)
    for status, want in (("ok", "ok"), ("weird", None)):
        body = {"exit_code": 0, "timed_out": False, "stdout": "{}", "events": {"model_call": [{"n": 1}]}}
        body.update(content=payload, content_status=status)
        monkeypatch.setattr(sys, "stdin", type("S", (), {"buffer": io.BytesIO(json.dumps(body).encode())})())
        monkeypatch.setattr(keyed_run.os, "environ", dict(ENV))
        monkeypatch.setattr(transcript_stage, "stage", lambda *a, **k: None)
        assert transcript_stage.record_main() == 0
        text = (work / "results" / f"{ROUTE}.json").read_text()
        got = json.loads(text)
        assert got["exit_code"] == 0 and got["content_status"] == want and "PRIVATE-BODY" not in text


def test_capture_marker_names_the_stage_module() -> None:
    from scripts.personas import transcript_ingest_account as transcript_ingest

    assert (ROOT / transcript_ingest.CAPTURE_MARKER).is_file()
    assert transcript_ingest.CAPTURE_MARKER == "scripts/personas/transcript_stage.py"
