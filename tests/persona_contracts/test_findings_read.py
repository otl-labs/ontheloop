"""The read-only two-lane findings read over recorded verb and check-run fixtures (rec-5742)."""

from __future__ import annotations

import ast
import base64
import hashlib
import json
from typing import Any

import pytest

from scripts.persona_contracts import ROOT, findings_read
from scripts.personas import findings_record

APP = 55
HEAD = "d" * 40
OTHER = "e" * 40
SRC = ROOT / "scripts" / "persona_contracts" / "findings_read.py"


def _finding(n: int = 1) -> dict[str, Any]:
    return {"id": f"a.py:{n}:testing", "severity": "High", "origin": "judgement", "anchor": f"a.py:{n}"}


def _line(route: str = "code_reviewer", ref: str = "litellm:gha:9/1/run/1/run", head: str = HEAD, **over: Any) -> str:
    facts = {
        "route": route,
        "head_sha": head,
        "run_ref": ref,
        "run_outcome": "verdict",
        "served_models": ["m0", "m1"],
        "served_model": "m0",
    } | over
    result = None if facts["run_outcome"] != "verdict" else {"verdict": "REVISE", "findings": [_finding()]}
    return findings_record.render(facts, result)


def _check(cid: int, route: str = "code_reviewer", app: int = APP, text: str = "", title: str = "t") -> dict[str, Any]:
    return {"id": cid, "name": f"persona-verdict/{route}", "app": {"id": app}, "output": {"text": text, "title": title}}


class Github:
    def __init__(self, checks: dict[str, list[dict[str, Any]]], runs: list[dict[str, Any]], status: int = 200) -> None:
        self.checks, self.runs, self.status, self.paths = checks, runs, status, []

    def __call__(self, path: str) -> tuple[int, bytes]:
        self.paths.append(path)
        if self.status != 200:
            return self.status, b"{}"
        if "/actions/workflows/" in path:
            return 200, json.dumps({"workflow_runs": self.runs}).encode()
        head = path.split("/commits/")[1].split("/")[0]
        listed = self.checks.get(head, [])
        if "filter=all" not in path:
            latest: dict[str, dict[str, Any]] = {}
            for c in listed:
                if c["name"] not in latest or c["id"] > latest[c["name"]]["id"]:
                    latest[c["name"]] = c
            listed = list(latest.values())
        return 200, json.dumps({"check_runs": listed}).encode()


def _run(sha: str, conclusion: str = "success") -> dict[str, Any]:
    return {"display_title": f"persona-verdict pull_request {sha}", "conclusion": conclusion}


def test_both_lanes_project_rows_and_foreign_app_runs_are_ignored() -> None:
    checks = {HEAD: [_check(1, text=_line()), _check(2, app=7, text=_line(ref="litellm:gha:evil/1/run/1/run"))]}
    rows, gaps = findings_read.read_actions(Github(checks, [_run(HEAD)]), "o/r", APP, "2026-11-27", "2026-11-28")
    assert gaps == [] and [r.finding_ordinal for r in rows] == [0, 1]
    first = rows[0]
    assert (first.lane, first.agent_type, first.run_ref, first.run_outcome, first.verdict) == (
        "actions",
        "code-review",
        "litellm:gha:9/1/run/1/run",
        "verdict",
        "REVISE",
    )
    assert (first.tenant_id, first.project_id, first.agent_run_id, first.served_model, first.subject_sha) == (
        None,
        None,
        None,
        "m0",
        HEAD,
    )
    assert rows[1].finding_id == "a.py:1:testing" and rows[1].anchor == "a.py:1"
    failed = _line(run_outcome="persona_failure", failure_id="review_incomplete")
    rows, _ = findings_read.read_actions(
        Github({HEAD: [_check(3, text=failed)]}, [_run(HEAD)]), "o/r", APP, "2026-11-27", "2026-11-27"
    )
    assert [(r.run_outcome, r.failure_id, r.verdict) for r in rows] == [("persona_failure", "review_incomplete", None)]
    lane = _in_session_fixture()
    both = findings_read.read_in_session(*lane, "2026-11-25", "2026-11-25")
    assert {r.lane for r in both} == {"in_session"} and {r.run_ref for r in both} == {"toolu_1"}


@pytest.mark.parametrize(
    ("event", "read"), [("pull_request", True), ("pull_request_target", True), ("workflow_dispatch", False)]
)
def test_a_verdict_the_trusted_plan_started_is_read_like_any_other(event: str, read: bool) -> None:
    run = {"display_title": f"persona-verdict {event} {HEAD}", "conclusion": "success"}
    got, _ = findings_read.read_actions(
        Github({HEAD: [_check(1, text=_line())]}, [run]), "o/r", APP, "2026-11-27", "2026-11-27"
    )
    assert bool(got) is read


def test_missing_records_are_gaps_and_reruns_dedupe_by_run_ref() -> None:
    checks = {
        HEAD: [
            _check(1, text=_line()),
            _check(4, text=_line(ref="litellm:gha:9/1/run/1/run", run_outcome="host_failure", failure_id="timed_out")),
            _check(2, "decision_scout", text="nothing", title="verdict NO_FLAGS (carried from abc)"),
            _check(3, "plan_critic", text="nothing"),
            _check(5, text=_line(head=OTHER)),
        ],
    }
    runs = [_run(HEAD), _run(OTHER, "cancelled"), _run("f" * 40, "cancelled")]
    runs.append({"display_title": "something else", "conclusion": "cancelled"})
    rows, gaps = findings_read.read_actions(Github(checks, runs), "o/r", APP, "2026-11-27", "2026-11-27")
    assert (
        {r.run_ref for r in rows} == {"litellm:gha:9/1/run/1/run"} and rows[0].run_outcome == "host_failure" and len(rows) == 1
    )
    assert {(g["head_sha"], g["route"], g["reason"]) for g in gaps} == {
        (HEAD, "decision_scout", "carried"),
        (HEAD, "plan_critic", "no_record"),
        (OTHER, "", "cancelled"),
        ("f" * 40, "", "cancelled"),
    }
    for status, code in ((403, "rate_limited"), (500, "http_500")):
        with pytest.raises(findings_read.ReadError, match=code):
            findings_read.read_actions(Github({}, [], status), "o/r", APP, "2026-11-27", "2026-11-27")
    endless = Github({}, [_run(HEAD)] * findings_read.PER_PAGE)
    with pytest.raises(findings_read.ReadError, match="listing_not_complete"):
        findings_read.read_actions(endless, "o/r", APP, "2026-11-27", "2026-11-27")


def _b64(text: str) -> dict[str, Any]:
    data = text.encode()
    return {
        "data": base64.b64encode(data).decode(),
        "length": len(data),
        "storage": "inline",
        "masked_bytes": len(data),
        "masked_sha256": hashlib.sha256(data).hexdigest(),
    }


def _in_session_fixture(final: str | None = None) -> tuple[Any, Any]:
    block = "PERSONA_RESULT: " + json.dumps(
        {"verdict": "PROCEED", "findings": [], "subject_sha": "1" * 40, "subject_dirty": False}
    )
    entry = json.dumps({"message": "Report\n" + block}) if final is None else final
    agent = {
        "event_kind": "close",
        "agent_type": "code-review",
        "observation_id": "o1",
        "agent_run_id": "run-1",
        "tenant_id": "t",
        "project_id": "p",
        "session_id": "child",
        "entity_ref": "toolu_1",
        "definition_sha256": "a" * 64,
    }
    trs = [
        {
            "session_id": "child",
            "origin": "agent",
            "purpose": "response",
            "source_ordinal": 62,
            "event_id": "e62",
            "producer": "claude_code",
            "parser_version": 11,
        },
        {
            "session_id": "child",
            "origin": "agent",
            "purpose": "tool_input",
            "source_ordinal": 63,
            "event_id": "e63",
            "producer": "claude_code",
            "parser_version": 11,
        },
        {
            "session_id": "other",
            "origin": "agent",
            "purpose": "response",
            "source_ordinal": 99,
            "event_id": "e99",
            "producer": "claude_code",
            "parser_version": 11,
        },
    ]
    entries = [
        {"table_name": "telemetry_agents", "row_json": json.dumps(agent), "total_rows": 5, "roots_in_tree": 1},
        {
            "table_name": "telemetry_agents",
            "row_json": json.dumps({**agent, "event_kind": "open"}),
            "total_rows": 5,
            "roots_in_tree": 1,
        },
        {
            "table_name": "telemetry_agents",
            "row_json": json.dumps({**agent, "agent_run_id": "r2", "observation_id": None}),
            "total_rows": 5,
            "roots_in_tree": 1,
        },
        *[
            {"table_name": "telemetry_transcripts", "row_json": json.dumps(t), "total_rows": 5, "roots_in_tree": 1}
            for t in trs[:2]
        ],
    ]
    texts = {"e62": "Fine (internal label). Report.", "e63": entry}

    class Named:
        def __call__(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            if verb == "telemetry_root_sessions":
                return [{"session_id": "root"}]
            return entries if params["offset"] == 0 else []

    class Content:
        calls: list[dict[str, Any]] = []

        def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            assert verb == "transcript_row_masked" and params["session_id"] == "child"
            self.calls.append(params)
            return [_b64(texts[params["event_id"]])]

    return Named(), Content()


def test_escaped_entry_is_decoded_and_no_text_is_printed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    named, content = _in_session_fixture()
    rows = findings_read.read_in_session(named, content, "2026-11-25", "2026-11-25")
    assert len(rows) == 1 and (rows[0].verdict, rows[0].parse_status, rows[0].subject_sha) == ("PROCEED", "parsed", "1" * 40)
    assert rows[0].source_event_id == "e63" and rows[0].run_ref == "toolu_1" and rows[0].agent_run_id == "run-1"
    assert findings_read.decode_entry('{"message":"a\\nb","n":3}') == "a\nb" and findings_read.decode_entry("plain") == "plain"
    named, content = _in_session_fixture(final=json.dumps({"message": "no block at all"}))
    rows = findings_read.read_in_session(named, content, "2026-11-25", "2026-11-25")
    assert (rows[0].parse_status, rows[0].run_outcome) == ("block_absent", "unreadable")
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda: APP)
    monkeypatch.setattr(findings_read, "read_in_session", lambda *a: [])
    github = Github({HEAD: [_check(1, text=_line() + "\n- a.py:1:testing: SECRET TITLE")]}, [_run(HEAD)])
    monkeypatch.setattr(findings_read, "_github_get", github)
    assert findings_read.main(["--day-from", "2026-11-27", "--day-to", "2026-11-27", "--lane", "actions"]) == 0
    out = capsys.readouterr().out
    assert "SECRET" not in out and '"lane": "actions"' in out and all(json.loads(line) for line in out.splitlines())
    assert findings_read.main(["--day-from", "bad", "--day-to", "x"]) == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_in_session_subjects_carry_the_printed_scout_fingerprint() -> None:
    fp = "v1:" + "c" * 64
    other = "v1:" + "d" * 64
    block = "PERSONA_RESULT: " + json.dumps(
        {"verdict": "PROCEED", "findings": [], "subject_sha": "1" * 40, "subject_dirty": False}
    )
    final = json.dumps({"message": f"scout_input_fingerprint={other}\nlater\nscout_input_fingerprint={fp}\n{block}"})
    named, content = _in_session_fixture(final=final)
    rows, subjects = findings_read.read_in_session_subjects(named, content, "2026-11-25", "2026-11-25")
    assert subjects == {"run-1": fp}
    assert rows == findings_read.read_in_session(named, content, "2026-11-25", "2026-11-25")
    named, content = _in_session_fixture()
    assert findings_read.read_in_session_subjects(named, content, "2026-11-25", "2026-11-25")[1] == {}
    assert findings_read.printed_fingerprint("xscout_input_fingerprint=v1:" + "e" * 63) is None
    assert findings_read.printed_fingerprint(None) is None


def test_in_session_subject_lines_set_the_rows_judged_commit() -> None:
    import yaml

    block = "PERSONA_RESULT: " + json.dumps(
        {"verdict": "PROCEED", "findings": [], "subject_sha": "1" * 40, "subject_dirty": False}
    )
    first, last = "a" * 40, "b" * 40
    lines = f"scout_subject_sha={first}\nscout_subject_dirty=false\nscout_subject_sha={last}\nscout_subject_dirty=true"
    named, content = _in_session_fixture(final=json.dumps({"message": f"{lines}\n{block}"}))
    rows, subjects = findings_read.read_in_session_subjects(named, content, "2026-11-25", "2026-11-25")
    assert [(r.subject_sha, r.subject_dirty) for r in rows] == [(last, True)] and subjects == {}
    assert findings_read.printed_subject(lines) == (last, True)
    for partial in (
        f"scout_subject_sha={last}",
        "scout_subject_dirty=true",
        f"xscout_subject_sha={last}\nscout_subject_dirty=true",
    ):
        named, content = _in_session_fixture(final=json.dumps({"message": f"{partial}\n{block}"}))
        rows, _ = findings_read.read_in_session_subjects(named, content, "2026-11-25", "2026-11-25")
        assert [(r.subject_sha, r.subject_dirty) for r in rows] == [("1" * 40, False)]
        assert findings_read.printed_subject(partial) is None
    assert findings_read.printed_subject(None) is None

    fields = yaml.safe_load((ROOT / "docs" / "contracts" / "telemetry_persona_findings.yaml").read_text(encoding="utf-8"))[
        "fields"
    ]
    assert "scout_subject_sha" in fields["subject_sha"]["derivation"]["formula"]
    assert "scout_subject_dirty" in fields["subject_dirty"]["derivation"]["formula"]


def test_in_session_rows_carry_the_served_model_of_their_model_calls() -> None:
    named, content = _in_session_fixture()

    def call(session: str, model: str, ordinal: int) -> dict[str, Any]:
        row = {"observation_type": "model_call", "session_id": session, "model": model, "source_ordinal": ordinal}
        return {"table_name": "telemetry_observations", "row_json": json.dumps(row), "total_rows": 5, "roots_in_tree": 1}

    base = named

    def with_calls(verb: str, **params: Any) -> list[dict[str, Any]]:
        rows = base(verb, **params)
        if verb == "session_tree_rows" and params["offset"] == 0:
            return [*rows, call("child", "model-a", 1), call("child", "model-b", 2), call("other", "model-x", 9)]
        return rows

    rows = findings_read.read_in_session(with_calls, content, "2026-11-25", "2026-11-25")
    assert [r.served_model for r in rows] == ["model-b"]
    rows = findings_read.read_in_session(named, content, "2026-11-25", "2026-11-25")
    assert [r.served_model for r in rows] == [None]


def test_the_read_imports_no_writer_and_writes_nothing() -> None:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names += [f"{node.module}.{a.name}" for a in node.names]
    text = SRC.read_text(encoding="utf-8")
    assert not any(bad in name for name in names for bad in ("writer", "ops_data_portal", "file_rec", "update_rec"))
    assert '"POST"' not in text and '"PUT"' not in text and '"PATCH"' not in text and '"DELETE"' not in text
    assert 'request("GET"' in text


def test_a_head_with_one_completed_run_is_not_a_cancelled_gap() -> None:
    runs = [_run(HEAD, "cancelled"), _run(HEAD, "success")]
    rows, gaps = findings_read.read_actions(Github({}, runs), "o/r", APP, "2026-11-27", "2026-11-27")
    assert rows == [] and gaps == []


def test_sent_actions_runs_are_not_read_as_in_session() -> None:
    key = sorted(findings_read._registry_keys().values())[0]
    agent = {
        "event_kind": "close",
        "agent_type": key,
        "observation_id": None,
        "agent_run_id": None,
        "tenant_id": "t",
        "project_id": "p",
        "session_id": "litellm:gha:9/1/run/1",
        "entity_ref": "litellm:gha:9/1/run/1/run",
        "host_run_ref": "gha:9/1/run/1",
        "workflow_run_id": "9",
    }
    entries = [{"table_name": "telemetry_agents", "row_json": json.dumps(agent), "total_rows": 1, "roots_in_tree": 1}]

    class Named:
        def __call__(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            if verb == "telemetry_root_sessions":
                return [{"session_id": "litellm:gha:9/1/run/1"}]
            return entries if params["offset"] == 0 else []

    assert findings_read.read_in_session(Named(), object(), "2026-11-25", "2026-11-25") == []


def test_read_actions_lists_per_day_and_guards_total_count() -> None:
    get = Github({}, [_run(HEAD)])
    findings_read.read_actions(get, "o/r", APP, "2026-11-25", "2026-11-27")
    listing = [p for p in get.paths if "/actions/workflows/" in p]
    for day in ("2026-11-25", "2026-11-26", "2026-11-27"):
        assert sum(f"runs?created={day}&" in p for p in listing) == 1
    assert not any(".." in p for p in listing)

    def served(rows: int, total: int | None) -> Any:
        def get(path: str) -> tuple[int, bytes]:
            page = int(path.rsplit("page=", 1)[1])
            start = (page - 1) * findings_read.PER_PAGE
            doc: dict[str, Any] = {"workflow_runs": [_run(HEAD)] * max(0, min(findings_read.PER_PAGE, rows - start))}
            if total is not None:
                doc["total_count"] = total
            return 200, json.dumps(doc).encode()

        return get

    with pytest.raises(findings_read.ReadError, match="listing_not_complete"):
        findings_read.read_actions(served(150, 400), "o/r", APP, "2026-11-27", "2026-11-27")
    cap = findings_read.RESULT_CAP
    for total in (cap, None):
        with pytest.raises(findings_read.ReadError, match="listing_not_complete"):
            findings_read.day_runs(served(cap, total), "o/r", "2026-11-27")
    assert len(findings_read.day_runs(served(150, 150), "o/r", "2026-11-27")) == 150


def test_head_check_listing_reads_every_attempt() -> None:
    first, second = "litellm:gha:9/1/run/1/run", "litellm:gha:9/2/run/1/run"
    checks = {
        HEAD: [
            _check(1, "plan_critic", text=_line("plan_critic", first)),
            _check(2, "plan_critic", text=_line("plan_critic", second)),
        ],
        OTHER: [
            _check(8, "plan_critic", text="nothing", title=findings_read.RESCOUT_TITLE),
            _check(3, "plan_critic", text="nothing"),
        ],
    }
    for order in (checks[OTHER], list(reversed(checks[OTHER]))):
        github = Github({**checks, OTHER: order}, [_run(HEAD), _run(OTHER)])
        rows, gaps = findings_read.read_actions(github, "o/r", APP, "2026-12-01", "2026-12-01")
        assert {r.run_ref for r in rows} == {first, second}
        assert gaps == [{"head_sha": OTHER, "route": "plan_critic", "reason": "rescout_required"}]
        assert all("filter=all" in p for p in github.paths if "/check-runs" in p)
