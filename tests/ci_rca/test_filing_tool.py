"""scripts/ci_rca/filing_tool.py: one ci_rca record per evidence bundle, through the portal's own filing function."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

import anyio
import pytest
import requests
from mcp import Client, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from scripts import ops_data_portal
from scripts.ci_rca import evidence, filing_tool
from scripts.ops_data_portal import FileRecOutcome
from scripts.ops_portal import ci_rca_schema

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "ci_rca" / "smoke"
A, B = "a" * 64, "b" * 64
RCA: dict[str, Any] = {
    "schema_version": 2,
    "proximate_cause": "tests/x.py::test_it failed: AssertionError: assert 1 == 2, reported by the main-validate job's "
    "unit test step on the merged commit.",
    "why_chain": [
        "The assertion compares the count the module returns with a value written before the module changed.",
        'The change passed its pull request because "--pre" selected no test for it; $(true) and `x` stay literal.',
        "The selection map is missing the edge from the module to its test, scripts/checks/x.py:12.",
    ],
    "detection_gap": {
        "earliest_viable_gate": "pre",
        "actual_gate_that_caught_it": "CI",
        "gap_explanation": "The fast tier selects tests by import edges, and this module reaches its test only through a data "
        "file, so the test did not run before merge (scripts/checks/x.py:12).",
    },
    "recurrence_class": "novel",
    "repair_track": "product_regression",
    "corrective_action": "Update the expected count in the module's own table and add the module to the selection map so "
    "that its test runs before merge.\nThen re-run the test.",
    "unobserved_steps": [{"job_id": 1, "step_index": 2}],
}
ARGS: dict[str, Any] = {
    "bundle_sha256": A,
    "title": "Count table is stale after the module split",
    "file": "scripts/checks/x.py",
    "context": "main-validate failed in the unit test step: tests/x.py::test_it raised AssertionError: assert 1 == 2. The "
    "module's table still holds the old count.",
    "acceptance": "bin/venv-python -m pytest tests/ci_rca/test_filing_tool.py::test_files_one_record -q",
    "effort": "S",
    "priority": "Critical",
    "rca": RCA,
}


class Portal:
    """Stands in for file_rec_with_outcome; each entry of replies is returned or raised in turn."""

    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], dict[str, Any]]] = []
        self.replies: list[Any] = []

    def __call__(self, fields: dict[str, Any], *, context_v2_json: dict[str, Any]) -> FileRecOutcome:
        self.calls.append((fields, context_v2_json))
        print("portal chatter")
        reply = self.replies.pop(0) if self.replies else FileRecOutcome(f"rec-{len(self.calls)}", True, None)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def portal(monkeypatch: pytest.MonkeyPatch) -> Portal:
    stand_in = Portal()
    monkeypatch.setattr(ops_data_portal, "file_rec_with_outcome", stand_in)
    monkeypatch.setenv("S3_LOG_BUCKET", "bucket")
    return stand_in


@pytest.fixture
def call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., types.CallToolResult]:
    bundles = tmp_path / "bundles"
    bundles.mkdir()
    monkeypatch.setenv("CI_RCA_BUNDLE_EMIT_DIR", str(bundles))
    schema = filing_tool.input_schema()

    def run(*shas: str, name: str = filing_tool.TOOL_NAME, drop: str = "", **change: Any) -> types.CallToolResult:
        for sha in shas:
            (bundles / f"{sha}.json").write_text("{}", encoding="utf-8")
        args = {k: v for k, v in {**copy.deepcopy(ARGS), **change}.items() if k != drop}
        return filing_tool.call_tool(schema, name, args, slots_file=tmp_path / "slots.json")

    return run


def _text(result: types.CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, types.TextContent)
    return block.text


def test_files_one_record(portal: Portal, call: Callable[..., Any], capsys: pytest.CaptureFixture[str]) -> None:
    result = call(A)
    assert not result.is_error
    assert json.loads(_text(result)) == {"rec_id": "rec-1", "inserted": True, "reason": None}
    ((fields, context),) = portal.calls
    assert fields == {
        **{k: ARGS[k] for k in ("title", "file", "context", "acceptance", "effort", "priority")},
        "source": "ci_rca",
        "status": "open",
    }
    ref = {"sha256": A, "s3_uri": f"s3://bucket/ci-rca-evidence/{A}.json", "upload_status": "ok"}
    assert context == {**RCA, "evidence_bundle_ref": ref}
    captured = capsys.readouterr()
    assert captured.out == "" and "portal chatter" in captured.err


def test_risk_is_passed_when_given(portal: Portal, call: Callable[..., Any]) -> None:
    assert not call(A, risk="low").is_error
    assert portal.calls[0][0]["risk"] == "low"


@pytest.mark.parametrize("name", ["title", "file", "context", "acceptance", "effort", "priority", "rca"])
def test_a_missing_field_is_named(portal: Portal, call: Callable[..., Any], name: str) -> None:
    result = call(A, drop=name)
    assert result.is_error and _text(result).startswith("refused:") and name in _text(result)
    assert portal.calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"title": "  "},
        {"file": ""},
        {"effort": "huge"},
        {"priority": "critical"},
        {"risk": "none"},
        {"rca": "text"},
        {"rca": {**RCA, "schema_version": 1}},
        {"rca": {**RCA, "evidence_bundle_ref": {"sha256": B}}},
        {"rca": {**RCA, "agent_failure": "x"}},
        {"source": "human"},
        {"status": "closed"},
        {"profile": "p"},
        {"tags": ["t"]},
        {"dependencies": ["rec-1"]},
    ],
    ids=lambda c: "-".join(c),
)
def test_a_wrong_or_extra_field_is_refused(portal: Portal, call: Callable[..., Any], change: dict[str, Any]) -> None:
    result = call(A, **change)
    assert result.is_error and _text(result).startswith("refused:")
    assert portal.calls == []
    assert not call(A).is_error


def test_accepted_values_come_from_the_contract() -> None:
    from scripts.ops_portal.cli import _build_parser

    actions = {a.dest: a.choices for a in _build_parser()._actions}
    properties = filing_tool.input_schema()["properties"]
    for name in ("effort", "priority", "risk"):
        assert properties[name]["enum"] == actions[name]


def test_rca_fields_are_the_context_models() -> None:
    set_by_code = {"evidence_bundle_ref", "warn_mode_reject", "fingerprint", "failure_category", "occurrence_count"}
    set_by_code |= {"last_seen", "regression_of", "fixed_by_sha", "affected_nodeids", "flaky", "escape_class", "class_key"}
    set_by_code |= {"unobserved_steps_authoritative", "closure_artifact", "closure_waiver_category", "closure_waiver_reason"}
    set_by_code |= {"repair_track_confirmed", "workflow_tier", "agent_failure"}
    rca = filing_tool.input_schema()["properties"]["rca"]
    model = ci_rca_schema.CiRcaContext.model_json_schema()
    assert set(rca["properties"]) - {"escape_mode"} == set(model["properties"]) - set_by_code
    assert set(model["required"]) <= set(rca["required"])
    assert "detection_gap" in rca["properties"]["escape_mode"]["description"]
    gap, model_gap = rca["properties"]["detection_gap"], model["$defs"]["_DetectionGap"]
    assert set(gap["properties"]) == set(model_gap["properties"])
    assert set(gap["required"]) == set(model_gap["required"])
    assert set(rca["properties"]["unobserved_steps"]["items"]["properties"]) == set(
        model["$defs"]["_UnobservedStep"]["properties"]
    )


def test_each_bundle_takes_one_record(portal: Portal, call: Callable[..., Any]) -> None:
    first, second = call(A, B), call(A, B, bundle_sha256=B)
    assert [json.loads(_text(r))["rec_id"] for r in (first, second)] == ["rec-1", "rec-2"]
    again = call(A, B, title="Another title")
    assert json.loads(_text(again)) == {"rec_id": "rec-1", "inserted": False, "reason": "already_filed"}
    assert len(portal.calls) == 2


@pytest.mark.parametrize("sha", ["", B, "none", "../x"])
def test_an_unknown_bundle_is_refused(portal: Portal, call: Callable[..., Any], sha: str) -> None:
    result = call(A, bundle_sha256=sha)
    assert result.is_error and A in _text(result)
    assert portal.calls == []


def test_a_file_that_is_not_named_by_a_sha_is_not_a_bundle(portal: Portal, call: Callable[..., Any]) -> None:
    assert call("notes", bundle_sha256="notes").is_error
    assert portal.calls == []


def test_a_run_without_bundles_takes_one_record(portal: Portal, call: Callable[..., Any]) -> None:
    assert call().is_error
    first = call(drop="bundle_sha256")
    assert json.loads(_text(first))["rec_id"] == "rec-1"
    assert "evidence_bundle_ref" not in portal.calls[0][1]
    assert json.loads(_text(call(drop="bundle_sha256")))["reason"] == "already_filed"
    assert len(portal.calls) == 1


def test_a_bundle_waiting_for_upload_is_recorded_as_such(
    portal: Portal, call: Callable[..., Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(evidence, "_PENDING_DIR", tmp_path)
    (tmp_path / f"{A}.json").write_text("{}", encoding="utf-8")
    call(A, B)
    call(bundle_sha256=B)
    assert [c[1]["evidence_bundle_ref"]["upload_status"] for c in portal.calls] == ["upload_failed", "ok"]


def test_a_portal_refusal_is_returned_and_can_be_corrected(portal: Portal, call: Callable[..., Any]) -> None:
    portal.replies = [ValueError("acceptance: banned form"), ValueError("title: too long")]
    for want in ("acceptance: banned form", "title: too long"):
        result = call(A)
        assert result.is_error and _text(result) == f"refused: {want}"
    assert not call(A).is_error


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("https://secret.example/x failed"),
        requests.exceptions.JSONDecodeError("https://secret.example/x", "", 0),
        json.JSONDecodeError("https://secret.example/x", "", 0),
        requests.exceptions.InvalidURL("https://secret.example/x"),
    ],
    ids=lambda e: type(e).__module__ + type(e).__name__,
)
def test_any_other_error_is_named_by_class_and_ends_the_bundle(
    portal: Portal, call: Callable[..., Any], error: Exception
) -> None:
    portal.replies = [error]
    result = call(A)
    assert result.is_error and _text(result) == f"file_ci_rca_rec failed: class={type(error).__name__}"
    assert "secret.example" not in result.model_dump_json()
    again = call(A)
    assert again.is_error and "did not finish" in _text(again)
    assert len(portal.calls) == 1


def test_a_duplicate_answer_is_reported(portal: Portal, call: Callable[..., Any]) -> None:
    portal.replies = [FileRecOutcome("rec-77", False, "ci_rca_open_duplicate")]
    assert json.loads(_text(call(A))) == {"rec_id": "rec-77", "inserted": False, "reason": "ci_rca_open_duplicate"}


def test_unreadable_slots_file_files_nothing(portal: Portal, call: Callable[..., Any], tmp_path: Path) -> None:
    (tmp_path / "slots.json").write_text("{", encoding="utf-8")
    assert _text(call(A)) == "file_ci_rca_rec failed: class=JSONDecodeError"
    assert portal.calls == []


def test_unknown_tool_name(portal: Portal, call: Callable[..., Any]) -> None:
    assert call(A, name="file_rec").is_error
    assert portal.calls == []


def _emit_bundle(directory: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(evidence, "_PENDING_DIR", directory.parent / "pending")
    argv = ["--no-upload", "--log-file", str(FIXTURES / "failed.log"), "--jobs-file", str(FIXTURES / "jobs.json")]
    argv += ["--retrieval-envelope", str(FIXTURES / "log-evidence.json"), "--workflow-name", "CI"]
    argv += ["--workflow-run-id", "900000001", "--emit-dir", str(directory)]
    evidence.main(argv)
    (path,) = directory.glob("*.json")
    return path.stem


def test_launched_from_its_config_it_files_to_the_sink_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sha = _emit_bundle(tmp_path / "bundles", monkeypatch)
    config = json.loads((ROOT / "scripts" / "ci_rca" / "filing_mcp.json").read_text(encoding="utf-8"))
    launch = config["mcpServers"][filing_tool.SERVER_NAME]
    sink = tmp_path / "sink.jsonl"
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "CI_RCA_BUNDLE_EMIT_DIR": str(tmp_path / "bundles"),
        "CI_RCA_SMOKE_SINK": str(sink),
        "CI_RCA_SMOKE_ID": "smoke-5",
        "CI_RCA_FORCE_RCA": "true",
        "AWS_EC2_METADATA_DISABLED": "true",
        "HTTPS_PROXY": "http://127.0.0.1:9",
    }
    params = StdioServerParameters(
        command=sys.executable, args=[*launch["args"], "--slots-file", str(tmp_path / "slots.json")], env=env, cwd=ROOT
    )

    async def session() -> dict[str, Any]:
        async with Client(stdio_client(params)) as client:
            tools = (await client.list_tools()).tools
            assert [t.name for t in tools] == [filing_tool.TOOL_NAME]
            result = await client.call_tool(filing_tool.TOOL_NAME, {**ARGS, "bundle_sha256": sha})
            assert not result.is_error, _text(result)
            return json.loads(_text(result))

    assert anyio.run(session) == {"rec_id": "smoke-5", "inserted": True, "reason": None}
    assert anyio.run(session)["reason"] == "already_filed"
    (line,) = sink.read_text(encoding="utf-8").splitlines()
    record = json.loads(line)["record"]
    assert (record["source"], record["status"], record["title"]) == ("ci_rca", "open", ARGS["title"])
    stored = json.loads(record["context_v2_json"])
    assert stored["evidence_bundle_ref"]["sha256"] == sha
    assert stored["why_chain"] == RCA["why_chain"] and stored["corrective_action"] == RCA["corrective_action"]


def test_served_in_process_it_lists_and_calls_its_one_tool(
    portal: Portal, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CI_RCA_BUNDLE_EMIT_DIR", str(tmp_path / "none"))
    args = {k: v for k, v in ARGS.items() if k != "bundle_sha256"}

    async def session() -> tuple[list[str], str]:
        async with Client(filing_tool.create_server(tmp_path / "slots.json")) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            return names, _text(await client.call_tool(filing_tool.TOOL_NAME, args))

    names, answer = anyio.run(session)
    assert names == [filing_tool.TOOL_NAME]
    assert json.loads(answer) == {"rec_id": "rec-1", "inserted": True, "reason": None}
    assert json.loads((tmp_path / "slots.json").read_text(encoding="utf-8")) == {"no-bundle": "rec-1"}


@pytest.mark.parametrize(("argv", "slots"), [([], filing_tool.SLOTS_FILE), (["--slots-file", "/x/s.json"], Path("/x/s.json"))])
def test_main_serves_with_the_slots_file(argv: list[str], slots: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[tuple[Any, ...]] = []
    monkeypatch.setattr(filing_tool, "create_server", lambda path: ("server", path))
    monkeypatch.setattr(filing_tool.anyio, "run", lambda *a: ran.append(a))
    filing_tool.main(argv)
    assert ran == [(filing_tool._run_stdio, ("server", slots))]
