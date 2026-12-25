from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from scripts.personas import execute, keyed_run

ROOT = Path(__file__).resolve().parents[2]
ROUTE = "canary_persona"
SHA = "a" * 40
GOOD = {"change_id": "o/r#1", "head_sha": SHA, "plan": "", "notes": "BLOCKING: x", "fixture_guidance": ""}
ENV = {
    "GITHUB_RUN_ID": "1",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_REPOSITORY": "o/r",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_SHA": SHA,
    "GITHUB_JOB": "run",
}
EVENTS = {"model_call": [{"n": 1}]}


def _tmp_root(tmp_path: Path, edit: Callable[[dict], None]) -> Path:
    root = tmp_path / "root"
    for rel in (execute.INDEX, "config/persona_image.yaml", f"{execute.CONTRACTS}/{ROUTE}.yaml"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, root / rel)
    index = root / execute.INDEX
    doc = yaml.safe_load(index.read_text(encoding="utf-8"))
    edit(next(row for row in doc["personas"] if row["persona"] == ROUTE))
    index.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return root


def _record(tmp_path: Path, root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[list[str]]]:
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": [ROUTE], "plan_paths": []}))
    (work / "prepared" / f"input-{ROUTE}.json").write_text(json.dumps(GOOD))
    calls: list[list[str]] = []

    def fake_main(argv: list[str]) -> int:
        calls.append(list(argv))
        return 0

    monkeypatch.setattr(keyed_run, "project_ref", lambda r: "ref")
    monkeypatch.setattr(keyed_run.telemetry_rows, "main", fake_main)
    raw = json.dumps({"exit_code": 0, "timed_out": False, "stdout": "{}", "events": EVENTS}).encode()
    assert keyed_run.record(ENV, work, root, raw) == 0
    return work, calls


def test_key_parameter_reads_the_checkout_it_is_given_from_any_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    homes = yaml.safe_load((ROOT / "ontheloop/settings/current_homes.yaml").read_text(encoding="utf-8"))["current_homes"]
    for role in keyed_run.JOB_ROLES.values():
        home = homes[keyed_run.KEY_ROW_PREFIX + role]["current_home"]
        assert home.startswith("/secret/") and keyed_run.key_parameter(ROOT, role) == home
    settings = tmp_path / "ontheloop/project.yaml"
    for role in ("primary", "no_such_role"):
        with pytest.raises(keyed_run.Refusal, match="key_parameter"):
            keyed_run.key_parameter(tmp_path if role == "primary" else ROOT, role)
        settings.parent.mkdir(exist_ok=True)
        settings.write_text("schema_version: 1\n", encoding="utf-8")
    with pytest.raises(keyed_run.Refusal, match="key_parameter"):
        keyed_run.key_parameter(tmp_path, "primary")


def test_record_tags_the_routed_personas_registry_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tmp_root(tmp_path, lambda row: row.update(registry_key="canary-persona-alt"))
    work, calls = _record(tmp_path, root, monkeypatch)
    sidecar = json.loads((work / "telemetry-in" / ROUTE / "host-run.json").read_text())
    assert sidecar["agent"] == "canary-persona-alt" and len(calls) == 1


def test_record_refuses_telemetry_for_a_route_with_no_registry_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tmp_root(tmp_path, lambda row: row.pop("registry_key"))
    work, calls = _record(tmp_path, root, monkeypatch)
    assert (work / "results" / f"telemetry-{ROUTE}.status").read_text() == "exit 2 REFUSED registry_key\n"
    assert not (work / "telemetry-in" / ROUTE / "host-run.json").exists() and calls == []
    assert json.loads((work / "results" / f"{ROUTE}.json").read_text())["stdout"] == "{}"


def test_registry_key_reads_the_index_row() -> None:
    assert execute.registry_key(ROOT, "canary_persona") == "canary-persona"
    assert execute.registry_key(ROOT, "code_reviewer") == "code-review"
    assert execute.registry_key(ROOT, "no_such_persona") is None


def test_registry_key_is_none_for_a_malformed_key(tmp_path: Path) -> None:
    root = _tmp_root(tmp_path, lambda row: row.update(registry_key="Bad Key"))
    assert execute.registry_key(root, ROUTE) is None
    assert execute.registry_key(tmp_path / "empty", ROUTE) is None


def test_implemented_verdict_route_is_accepted_and_pending_refused(tmp_path: Path) -> None:
    schema = execute.schema_for(ROOT, "code_reviewer", "input")
    assert schema is not None
    body = dict.fromkeys(schema["required"], "x")
    body["head_sha"] = SHA
    work = tmp_path / "ok"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": ["code_reviewer"]}))
    (work / "prepared" / "input-code_reviewer.json").write_text(json.dumps(body))
    assert keyed_run.prepared_request(work, ROOT) == ("code_reviewer", body)
    pending = tmp_path / "pending"
    (pending / "prepared").mkdir(parents=True)
    (pending / "prepared" / "routes.json").write_text(json.dumps({"routes": ["plan_critic"]}))
    synthetic = tmp_path / "synthetic"
    (synthetic / execute.INDEX).parent.mkdir(parents=True)
    index = yaml.safe_load((ROOT / execute.INDEX).read_text(encoding="utf-8"))
    for row in index["personas"]:
        if row["persona"] == "plan_critic":
            row["implementation"] = {"status": "pending", "owning_item": "T4.29:c3"}
    (synthetic / execute.INDEX).write_text(yaml.safe_dump(index), encoding="utf-8")
    with pytest.raises(keyed_run.Refusal) as exc:
        keyed_run.prepared_request(pending, synthetic)
    assert str(exc.value) == "route_kind"


def _hits(*rows: tuple[str, bool]) -> str:
    return json.dumps({"terms": [{"term": "t", "hits": [{"path": p, "line": 1, "in_bundle": b} for p, b in rows]}]})


def _record_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, events: object, body: dict | None = None) -> dict:
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": [ROUTE], "plan_paths": []}))
    (work / "prepared" / f"input-{ROUTE}.json").write_text(json.dumps(body or GOOD))
    (work / "prepared" / "resolution.json").write_text(json.dumps({"head_sha": "b" * 40}))
    monkeypatch.setattr(keyed_run, "checked_out_sha", lambda root: "c" * 40)
    monkeypatch.setattr(keyed_run, "_telemetry", lambda *a: None)
    raw = json.dumps({"exit_code": 0, "timed_out": False, "stdout": "{}", "events": events}).encode()
    assert keyed_run.record(ENV, work, ROOT, raw) == 0
    return json.loads((work / "results" / f"{ROUTE}.json").read_text())


def test_record_carries_reads_and_not_examined(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    none = _record_reads(tmp_path / "a", monkeypatch, {"turns": [{"kind": "tool"}]})
    assert none["reads"] == [] and none["trees"] == {"head": "b" * 40, "main": "c" * 40} and "not_examined" not in none
    reads = [
        {"tree": "head", "op": "read", "path": "./src/a.py", "result": "ok"},
        {"tree": "head", "op": "read", "path": "src/b.py", "result": "refused"},
        {"tree": "main", "op": "read", "path": "src/c.py", "result": "ok"},
        {"tree": "head", "op": "search", "path": "src/d.py", "result": "ok"},
    ]
    body = {
        **GOOD,
        "reference_hits": _hits(
            ("src/a.py", False), ("src/b.py", False), ("src/c.py", False), ("src/d.py", False), ("src/e.py", True)
        ),
    }
    body["reference_hits"] = json.loads(body["reference_hits"])
    got = _record_reads(tmp_path / "b", monkeypatch, {"turns": [{"reads": reads[:2]}, {"reads": reads[2:]}]}, body)
    assert len(got["reads"]) == 4 and got["not_examined"] == ["src/b.py", "src/c.py", "src/d.py"]
    many = [{"tree": "head", "op": "list", "path": str(i), "result": "ok"} for i in range(keyed_run.MAX_READS + 5)]
    dropped = _record_reads(tmp_path / "c", monkeypatch, {"turns": [{"reads": many}]})
    assert len(dropped["reads"]) == keyed_run.MAX_READS and dropped["reads_dropped"] is True
    for unreadable in (None, {"turns": "x"}, {"turns": [{"reads": "x"}]}, {"turns": [{"reads": ["x"]}]}):
        got = _record_reads(tmp_path / f"u{id(unreadable)}", monkeypatch, unreadable)
        assert got["reads_unknown"] is True and "reads" not in got and got["trees"]["head"] == "b" * 40


def _work(tmp_path: Path, body: dict) -> Path:
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": [ROUTE], "plan_paths": []}))
    (work / "prepared" / f"input-{ROUTE}.json").write_text(json.dumps(body))
    return work


def _request_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[str], tar: bytes | None) -> bytes:
    work = _work(tmp_path, body=GOOD)
    if tar is not None:
        (work / "prepared" / "head.tar").write_bytes(tar)
    monkeypatch.setattr(keyed_run, "assume_role", lambda env: {})
    monkeypatch.setattr(keyed_run, "_ssm_value", lambda creds, region, parameter: "KEY-1")
    monkeypatch.setattr(keyed_run, "tree_names", lambda root, route: names)
    out = tmp_path / "stdout"
    saved = os.dup(1)
    with out.open("wb") as handle:
        os.dup2(handle.fileno(), 1)
        try:
            assert keyed_run.request({**ENV, "PERSONA_ROLE": "primary", "RUNNER_TEMP": str(tmp_path)}, work, ROOT) == 0
        finally:
            os.dup2(saved, 1)
            os.close(saved)
    return out.read_bytes()


def _through_the_launcher_reader(raw: bytes, mode: str = "run") -> tuple[dict, bytes]:
    import threading

    from scripts.personas import egress_launcher as L

    read_fd, write_fd = os.pipe()

    def feed() -> None:
        with os.fdopen(write_fd, "wb") as sink:
            sink.write(raw)

    threading.Thread(target=feed).start()
    with os.fdopen(read_fd, "rb") as stream:
        line = stream.readline(L.MAX_REQUEST + 2)
        assert line.endswith(b"\n")
        request = L.parse_request(line[:-1], mode, {"deepseek/": {}})
        size = request.get("head_tree_bytes", 0)
        return request, stream.read(size) + (b"EXTRA" if stream.read(1) else b"")


def test_request_bytes_reach_the_launcher_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plain, tail = _through_the_launcher_reader(_request_bytes(tmp_path / "a", monkeypatch, [], None))
    assert "trees" not in plain and "head_tree_bytes" not in plain and tail == b""
    tar = bytes(range(256)) * 5000
    request, tail = _through_the_launcher_reader(_request_bytes(tmp_path / "b", monkeypatch, ["head", "main"], tar))
    assert request["trees"] == ["head", "main"] and request["head_tree_bytes"] == len(tar) and tail == tar
    main_only, tail = _through_the_launcher_reader(_request_bytes(tmp_path / "c", monkeypatch, ["main"], None))
    assert main_only["trees"] == ["main"] and "head_tree_bytes" not in main_only and tail == b""


def test_a_head_route_without_its_tar_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    work = _work(tmp_path, body=GOOD)
    monkeypatch.setattr(keyed_run, "tree_names", lambda root, route: ["head"])
    assert keyed_run.request({**ENV, "PERSONA_ROLE": "primary"}, work, ROOT) == keyed_run.EXIT_REFUSED
    captured = capfd.readouterr()
    assert captured.out == "" and "REFUSED head_tree" in captured.err


def _rows_file(results: Path, route: str) -> None:
    rows = {"batches": [{"table": "telemetry_agents", "rows": [{"session_started_at": "2026-11-27T10:00:00Z"}]}]}
    (results / f"telemetry-{route}.json").write_text(json.dumps(rows))


def test_record_carries_run_ref_definition_hash_and_served_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events = {
        "header": {"rendered_prompt_sha256": "c" * 64},
        "turns": [
            {"record": {"model": "m-b", "requested_model": "req"}},
            {"record": {"requested_model": "m-a"}},
            {"record": {"model": "m-b"}},
            {"attempts": [{"model": "attempt-only"}]},
        ],
    }
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": [ROUTE], "plan_paths": []}))
    (work / "prepared" / f"input-{ROUTE}.json").write_text(json.dumps(GOOD))
    (work / "results").mkdir()
    monkeypatch.setattr(keyed_run, "_telemetry", lambda env, w, results, route, *a: _rows_file(results, route))
    raw = json.dumps({"exit_code": 0, "timed_out": False, "stdout": "{}", "events": events}).encode()
    assert keyed_run.record(ENV, work, ROOT, raw) == 0
    got = json.loads((work / "results" / f"{ROUTE}.json").read_text())
    assert got["run_ref"] == "litellm:gha:1/1/run/1/run" and got["session_started_at"] == "2026-11-27T10:00:00Z"
    assert got["definition_sha256"] == "c" * 64 and got["served_models"] == ["m-a", "m-b"]
    assert got["served_model"] == "m-b"
    fallback = {"turns": [{"record": {"model": "b-model"}}, {"record": {"model": "a-model"}}, {"attempts": []}]}
    assert keyed_run.served_model(fallback) == "a-model" and keyed_run.served_models(fallback) == ["a-model", "b-model"]
    assert keyed_run.served_model({"turns": [{"record": {}}]}) is None and keyed_run.served_model(None) is None
    assert keyed_run.run_ref({**ENV, "GITHUB_JOB": "run-fallback"}) == "litellm:gha:1/1/run-fallback/1/run"
    (work / "results" / f"telemetry-{ROUTE}.json").unlink()
    monkeypatch.setattr(keyed_run, "_telemetry", lambda *a: None)
    bad = {"header": {"rendered_prompt_sha256": "short"}, "turns": "x"}
    raw = json.dumps({"exit_code": 0, "timed_out": False, "stdout": "{}", "events": bad}).encode()
    assert keyed_run.record(ENV, work, ROOT, raw) == 0
    got = json.loads((work / "results" / f"{ROUTE}.json").read_text())
    assert (got["session_started_at"], got["definition_sha256"], got["served_models"]) == (None, None, [])


def test_early_return_records_carry_run_ref_or_null(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(name: str, env: dict[str, str], failure_file: bool, raw: bytes) -> dict:
        work = tmp_path / name
        (work / "prepared").mkdir(parents=True)
        (work / "prepared" / "routes.json").write_text(json.dumps({"routes": [ROUTE], "plan_paths": []}))
        if failure_file:
            (work / "prepared" / f"failure-{ROUTE}.json").write_text(json.dumps({"failure": "input_incomplete"}))
        assert keyed_run.record(env, work, ROOT, raw) == 0
        return json.loads((work / "results" / f"{ROUTE}.json").read_text())

    ref = "litellm:gha:1/1/run/1/run"
    assert run("a", ENV, True, b"")["run_ref"] == ref
    assert run("b", ENV, False, b"not json")["run_ref"] == ref
    got = run("c", {**ENV, "GITHUB_RUN_ID": "x1"}, False, b"not json")
    assert "run_ref" not in got and got["failure"] == "launcher_no_result"
    assert "run_ref" not in run("d", {**ENV, "GITHUB_JOB": "other"}, True, b"")
    assert keyed_run.run_ref({**ENV, "GITHUB_RUN_ATTEMPT": ""}) is None


def test_run_ordinal_reaches_sidecar_and_run_ref() -> None:
    env = {**ENV, "PERSONA_ROUTE": "decision_scout", "PERSONA_RUN_ORDINAL": "2"}
    sidecar = json.loads(keyed_run.sidecar_bytes(env, ROOT, "decision_scout") or b"{}")
    assert sidecar["host"]["retry_ordinal"] == 2
    assert keyed_run.run_ref(env) == "litellm:gha:1/1/run/2/run"
    other = {**env, "PERSONA_RUN_ORDINAL": "1"}
    assert keyed_run.run_ref(other) == "litellm:gha:1/1/run/1/run" != keyed_run.run_ref(env)
    assert keyed_run.run_ref(ENV) == "litellm:gha:1/1/run/1/run"


def test_persona_route_selects_a_listed_route_and_refuses_others(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    routes = ["decision_scout", "plan_critic"]
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": routes, "plan_paths": []}))
    assert keyed_run.route_selector({"PERSONA_ROUTE": "plan_critic"}, routes) == "plan_critic"
    assert keyed_run.route_selector({}, routes) is None
    for bad in ("other_route", "Bad Id", "", "plan_critic "):
        with pytest.raises(keyed_run.Refusal):
            keyed_run.route_selector({"PERSONA_ROUTE": bad}, routes)
    with pytest.raises(keyed_run.Refusal):
        keyed_run.prepared_request(work, ROOT, {})


def test_run_ordinal_without_route_or_malformed_defers() -> None:
    assert keyed_run.retry_ordinal({"PERSONA_RUN_ORDINAL": "2"}) is None
    assert keyed_run.retry_ordinal({"PERSONA_ROUTE": "decision_scout"}) is None
    for bad in ("0", "1000", "01", "x", "-1", ""):
        env = {**ENV, "PERSONA_ROUTE": "decision_scout", "PERSONA_RUN_ORDINAL": bad}
        assert keyed_run.retry_ordinal(env) is None
        assert keyed_run.sidecar_bytes(env, ROOT, "decision_scout") is None
        assert keyed_run.run_ref(env) is None


def test_public_rows_file_is_identical_under_either_policy(tmp_path: Path) -> None:
    golden = ROOT / "tests/fixtures/turn_capture/golden/litellm/tool_round_with_repair.json"
    files = json.loads(golden.read_text(encoding="utf-8"))["files"]
    (tmp_path / "events.json").write_text(files["events.json"], encoding="utf-8")
    outs = []
    for policy in ("full", "withheld"):
        host = {**json.loads(files["host-run.json"]), "content_policy": policy}
        (tmp_path / f"host-{policy}.json").write_text(json.dumps(host), encoding="utf-8")
        argv = ["--events", str(tmp_path / "events.json"), "--host-run", str(tmp_path / f"host-{policy}.json")]
        assert keyed_run.telemetry_rows.main([*argv, "--out", str(tmp_path / f"{policy}.json")]) == 0
        outs.append((tmp_path / f"{policy}.json").read_bytes())
    assert outs[0] == outs[1]
    assert json.loads(keyed_run.sidecar_bytes({**ENV, "GITHUB_JOB": "run"}, ROOT, "canary-persona") or b"null")


def test_put_staged_maps_status_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError

    calls: list[dict] = []

    def client_error(code: int) -> ClientError:
        return ClientError({"Error": {"Code": "x"}, "ResponseMetadata": {"HTTPStatusCode": code}}, "PutObject")

    cases = [
        (None, "staged"),
        (client_error(412), "staged"),
        (client_error(403), "denied"),
        (client_error(500), "error"),
        (ConnectTimeoutError(endpoint_url="u"), "timeout"),
        (EndpointConnectionError(endpoint_url="u"), "network"),
        (RuntimeError("x"), "error"),
    ]
    for failure, want in cases:

        class Client:
            def put_object(self, **kwargs: object) -> None:
                calls.append(kwargs)
                if failure is not None:
                    raise failure

        class Session:
            def client(self, *a: object, **k: object) -> Client:
                return Client()

        monkeypatch.setattr(keyed_run, "_session", lambda creds, region: Session())
        assert keyed_run.put_staged({}, "xx-test-1", "b", "k", b"body") == want
    assert calls[0] == {"Bucket": "b", "Key": "k", "Body": b"body", "ContentType": "application/json", "IfNoneMatch": "*"}
    _stage_put_checks(monkeypatch)


def _stage_put_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[object, ...]] = []

    def assume(env: object, policy: str | None = None) -> dict[str, str]:
        seen.append(("assume", policy))
        return {"k": "v"}

    def put(creds: object, region: str, bucket: str, key: str, body: bytes) -> str:
        seen.append(("put", creds, region, bucket, key, body))
        return "staged"

    monkeypatch.setattr(keyed_run, "assume_role", assume)
    monkeypatch.setattr(keyed_run, "put_staged", put)
    assert keyed_run.stage_put({}, "r", "b", "k", b"x", "POLICY") == "staged"
    assert seen == [("assume", "POLICY"), ("put", {"k": "v"}, "r", "b", "k", b"x")]

    def refuse(env: object, policy: str | None = None) -> dict[str, str]:
        raise keyed_run.Refusal("assume")

    monkeypatch.setattr(keyed_run, "assume_role", refuse)
    seen.clear()
    assert keyed_run.stage_put({}, "r", "b", "k", b"x", "P") == "assume" and not seen


def test_project_ref_reads_the_settings_file(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "ontheloop").mkdir(parents=True)
    (root / ".claude").mkdir()
    (root / ".claude" / "settings.json").write_text(
        json.dumps(
            {"hooks": {"SessionStart": [{"hooks": [{"command": "bash x/session_start_log_turn.sh --project-ref=flag/ref"}]}]}}
        )
    )
    project = root / "ontheloop" / "project.yaml"
    project.write_text("schema_version: 1\nclouds:\n  aws:\n    region: eu-west-2\n", encoding="utf-8")
    assert keyed_run.project_ref(root) is None
    project.write_text("schema_version: 1\nproject:\n  ref: example/project\n", encoding="utf-8")
    assert keyed_run.project_ref(root) == "example/project"
    project.write_text("schema_version: 1\nproject:\n  ref: has space\n", encoding="utf-8")
    assert keyed_run.project_ref(root) is None
    project.write_text("schema_version: 1\nproject: [\n", encoding="utf-8")
    assert keyed_run.project_ref(root) is None


@pytest.mark.parametrize("status,content,passed", [("ok", "{}\n", True), ("absent", "{}\n", False), ("ok", None, False)])
def test_telemetry_passes_content_only_when_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str, content: str | None, passed: bool
) -> None:
    argvs: list[list[str]] = []
    monkeypatch.setattr(keyed_run.telemetry_rows, "main", lambda argv: argvs.append(argv) or 0)
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "routes.json").write_text(json.dumps({"routes": [ROUTE], "plan_paths": []}))
    (work / "prepared" / f"input-{ROUTE}.json").write_text(json.dumps(GOOD))
    result = {"exit_code": 0, "timed_out": False, "stdout": "{}", "events": {}, "content_status": status, "content": content}
    assert keyed_run.record({**ENV, "GITHUB_JOB": "run"}, work, ROOT, json.dumps(result).encode()) == 0
    (argv,) = argvs
    assert ("--content" in argv) is passed
    staged = work / "telemetry-in" / ROUTE / "content.jsonl"
    assert staged.exists() is passed and (not passed or staged.read_text(encoding="utf-8") == content)


def test_telemetry_skips_content_it_cannot_encode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    argvs: list[list[str]] = []
    monkeypatch.setattr(keyed_run.telemetry_rows, "main", lambda argv: argvs.append(argv) or 0)
    keyed_run._telemetry({**ENV, "GITHUB_JOB": "run"}, tmp_path, tmp_path, "canary_persona", {}, ROOT, "\ud800")
    assert "--content" not in argvs[0]
