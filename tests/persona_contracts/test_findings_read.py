"""The read-only two-lane findings read over recorded verb and check-run fixtures (rec-5742)."""

from __future__ import annotations

import ast
import base64
import functools
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from scripts.persona_contracts import ROOT, findings_read
from scripts.personas import findings_record, run_listing
from src.common.ducklake_reader_client import ReaderBusyError, ResponseTooLargeError
from src.telemetry.identity import _assemble_ulid, decode_time_prefix
from tests.personas.telemetry_send_fakes import github_runs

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


DAY = "2026-11-25"


def _session(n: int, day: str = DAY) -> str:
    """A session id whose time prefix is *day*."""
    stamp = int(datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp() * 1000)
    return _assemble_ulid(stamp, n.to_bytes(10, "big"))


def _listed(n: int = 1, day: str = DAY, **over: Any) -> dict[str, Any]:
    """One persona_runs_window row."""
    base = {
        "persona": "code-review",
        "producer": "claude_code",
        "model": None,
        "agent_run_id": f"run-{n}",
        "session_id": _session(n, day),
        "entity_ref": f"toolu_{n}",
        "definition_sha256": "a" * 64,
        "tenant_id": "t",
        "project_id": "p",
        "transcript_row_count": 3,
        "derivation_conflicted": False,
    }
    return base | over


def _row(session: str, event_id: str, text: str | None, **over: Any) -> dict[str, Any]:
    """One served row of transcript_last_rows_masked, in conversation order."""
    base = {
        "session_id": session,
        "producer": "claude_code",
        "event_id": event_id,
        "parser_version": 11,
        "purpose": "response",
        "origin": "agent",
        "omitted_reason": None,
        "text": text,
        "masked_sha256": None if text is None else hashlib.sha256(text.encode()).hexdigest(),
        "elided_bytes": 0,
    }
    return base | over


class Named:
    """The telemetry reader: only persona_runs_window is served."""

    def __init__(self, *runs: dict[str, Any]) -> None:
        self.runs, self.calls = list(runs), []

    def __call__(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        assert verb == "persona_runs_window", verb
        self.calls.append((params["persona"], params["day_from"], params["day_to"]))
        day = params["day_from"]
        return [
            r
            for r in self.runs
            if r["persona"] == params["persona"] and findings_read.session_day(r["session_id"]).isoformat() == day
        ]


class Content:
    """The content reader: last rows per session, at most *serve* sessions a call, whole rows for elided ones."""

    def __init__(self, rows: dict[str, list[dict[str, Any]]], whole: dict[str, str] | None = None, serve: int = 50) -> None:
        self.rows, self.whole, self.serve = rows, whole or {}, serve
        self.calls: list[list[str]] = []
        self.row_calls: list[str] = []

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        if verb == "transcript_row_masked":
            self.row_calls.append(params["event_id"])
            data = self.whole[params["event_id"]].encode()
            return [
                {
                    "data": base64.b64encode(data).decode(),
                    "length": len(data),
                    "storage": "inline",
                    "masked_bytes": len(data),
                    "masked_sha256": hashlib.sha256(data).hexdigest(),
                }
            ]
        assert verb == "transcript_last_rows_masked" and params["last_rows"] == findings_read.MAX_FETCH
        ids = params["session_ids"]
        self.calls.append(list(ids))
        served, rest = ids[: self.serve], ids[self.serve :]
        sessions = [{"session_id": i, "rows": self.rows.get(i, []), "conflicts": []} for i in served]
        return [{"sessions": sessions, "not_found": [], "unserved": rest}]


def _block(**over: Any) -> str:
    body = {"verdict": "PROCEED", "findings": [], "subject_sha": "1" * 40, "subject_dirty": False} | over
    return "PERSONA_RESULT: " + json.dumps(body)


def _in_session_fixture(final: str | None = None, **listed: Any) -> tuple[Named, Content]:
    entry = json.dumps({"message": "Report\n" + _block()}) if final is None else final
    run = _listed(1, **listed)
    sid = run["session_id"]
    rows = [_row(sid, "e62", "Fine (internal label). Report."), _row(sid, "e63", entry, purpose="tool_input")]
    return Named(run), Content({sid: rows})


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
    named, content = _in_session_fixture(model="model-b", closed_at=None)
    rows = findings_read.read_in_session(named, content, DAY, DAY)
    assert [r.served_model for r in rows] == ["model-b"]
    named, content = _in_session_fixture()
    rows = findings_read.read_in_session(named, content, DAY, DAY)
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
    # Producer claude_code stands for in-session only while every Actions run is litellm; a claude_cli backend changes this.
    run = _listed(1, producer="litellm", entity_ref="litellm:gha:9/1/run/1/run")
    assert findings_read.read_in_session(Named(run), object(), DAY, DAY) == []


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
    cap = run_listing.RESULT_CAP
    for total in (cap, None):
        with pytest.raises(findings_read.ReadError, match="listing_not_complete"):
            findings_read.day_runs(served(cap, total), "o/r", "2026-11-27")
    assert len(findings_read.day_runs(served(150, 150), "o/r", "2026-11-27")) == 150


def test_a_day_over_the_listing_cap_is_read_whole() -> None:
    noon = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    for total in (1000, 1064, 2300):
        runs = [
            _run(HEAD) | {"id": n, "created_at": (noon + timedelta(seconds=15 * n)).strftime("%Y-%m-%dT%H:%M:%SZ")}
            for n in range(total)
        ]
        other_day = {"id": -1, "created_at": "2026-12-24T00:00:00Z"}
        get = functools.partial(github_runs([*runs, _run(HEAD) | other_day]), "GET", token=None)
        rows = findings_read.day_runs(get, "o/r", "2026-12-23")
        assert [r["id"] for r in rows] == list(reversed(range(total)))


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


def test_one_comparison_reads_each_run_with_at_most_one_call() -> None:
    runs = [_listed(n) for n in range(1, 61)] + [_listed(99, transcript_row_count=0)]
    content = Content({r["session_id"]: [_row(r["session_id"], f"e{r['agent_run_id']}", _block())] for r in runs})
    named = Named(*runs)
    rows = findings_read.read_in_session(named, content, DAY, DAY, "code-review")
    assert named.calls == [("code-review", DAY, DAY)]
    assert [len(c) for c in content.calls] == [50, 10] and content.row_calls == []
    assert len(rows) == 61 and [r.parse_status for r in rows if r.run_ref == "toolu_99"] == ["content_unavailable"]


def test_no_persona_reader_loads_a_session_tree() -> None:
    for source in (SRC, ROOT / "scripts" / "personas" / "disposition" / "packets.py"):
        text = source.read_text(encoding="utf-8")
        for verb in ("read_tree", "telemetry_root_sessions", "session_tree_rows", "telemetry_verify"):
            assert verb not in text, (source.name, verb)
    named, content = _in_session_fixture()
    assert findings_read.read_in_session(named, content, DAY, DAY)
    assert {c[0] for c in named.calls} == set(findings_read._registry_keys().values())
    assert len(named.calls) == len({c[0] for c in named.calls})


def test_only_the_asked_persona_is_listed_and_read() -> None:
    mine = _listed(1, tenant_id="ten", project_id="proj", model="m")
    other = _listed(2, persona="decision-scout")
    content = Content({r["session_id"]: [_row(r["session_id"], "e1", _block())] for r in (mine, other)})
    named = Named(mine, other, _listed(3, producer="litellm"), {**mine})
    rows = findings_read.read_in_session(named, content, DAY, DAY, "code-review")
    assert [(r.tenant_id, r.project_id, r.agent_run_id, r.served_model) for r in rows] == [("ten", "proj", "run-1", "m")]
    assert content.calls == [[mine["session_id"]]] and named.calls == [("code-review", DAY, DAY)]


def test_an_unserved_run_or_elided_answer_is_read_whole() -> None:
    first, second = _listed(1), _listed(2)
    whole = json.dumps({"message": "long\n" + _block(verdict="REVISE")})
    content = Content(
        {
            first["session_id"]: [_row(first["session_id"], "e1", _block())],
            second["session_id"]: [
                _row(second["session_id"], "cut", "head ... tail", elided_bytes=10, masked_sha256="0" * 64)
            ],
        },
        whole={"cut": whole},
        serve=1,
    )
    rows = findings_read.read_in_session(Named(first, second), content, DAY, DAY, "code-review")
    assert [r.verdict for r in rows] == ["PROCEED", "REVISE"]
    assert content.calls == [[first["session_id"], second["session_id"]], [second["session_id"]]]
    assert content.row_calls == ["cut"]


def test_a_busy_reader_fails_typed_and_never_reads_as_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(findings_read.time, "sleep", waits.append)

    class Busy(Content):
        def __init__(self, failures: int) -> None:
            run = _listed(1)
            super().__init__({run["session_id"]: [_row(run["session_id"], "e1", _block())]})
            self.failures = failures

        def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            if self.failures:
                self.failures -= 1
                raise ReaderBusyError("named_read", 429, "busy", None)
            return super().named(verb, **params)

    rows = findings_read.read_in_session(Named(_listed(1)), Busy(2), DAY, DAY, "code-review")
    assert [r.verdict for r in rows] == ["PROCEED"] and waits == list(findings_read.BUSY_WAITS_S[:2])
    with pytest.raises(findings_read.ReadError, match="reader_busy"):
        findings_read.read_in_session(Named(_listed(1)), Busy(99), DAY, DAY, "code-review")


def test_the_last_agent_row_with_a_result_wins_over_prompts_and_tool_results() -> None:
    run = _listed(1)
    sid = run["session_id"]

    def read(*rows: dict[str, Any]) -> Any:
        return findings_read.read_in_session(Named(run), Content({sid: list(rows)}), DAY, DAY, "code-review")[0]

    got = read(_row(sid, "e1", _block(verdict="REVISE")), _row(sid, "e2", _block()), _row(sid, "e3", "bye"))
    assert (got.source_event_id, got.verdict) == ("e2", "PROCEED")
    got = read(_row(sid, "e1", "first"), _row(sid, "e2", "second"))
    assert (got.source_event_id, got.run_outcome) == ("e1", "unreadable")
    got = read(_row(sid, "e1", None, omitted_reason="too_large"))
    assert (got.source_event_id, got.parse_status) == ("e1", "block_absent")
    with pytest.raises(Exception, match="masked_sha256"):
        read(_row(sid, "e1", "text", masked_sha256="0" * 64))


def test_a_413_halves_the_ids_and_a_missing_or_conflicted_run_is_loud(capsys: pytest.CaptureFixture[str]) -> None:
    runs = [_listed(n) for n in range(1, 4)]
    rows_by = {r["session_id"]: [_row(r["session_id"], f"e{i}", _block())] for i, r in enumerate(runs)}

    class Small(Content):
        def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            if len(params["session_ids"]) > 1:
                self.calls.append(params["session_ids"])
                raise ResponseTooLargeError("named_read", "too large", None)
            return super().named(verb, **params)

    content = Small(rows_by)
    assert len(findings_read.read_in_session(Named(*runs), content, DAY, DAY, "code-review")) == 3
    assert [len(c) for c in content.calls] == [3, 1, 2, 1, 1]

    class Refused(Content):
        def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            raise ResponseTooLargeError("named_read", "too large", None)

    with pytest.raises(findings_read.ReadError, match="too_large"):
        findings_read.read_in_session(Named(runs[0]), Refused({}), DAY, DAY, "code-review")

    class Gone(Content):
        def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            return [{"sessions": [], "not_found": params["session_ids"], "unserved": []}]

    class Silent(Content):
        def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            return [{"sessions": [], "not_found": [], "unserved": []}]

    class Stuck(Content):
        def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
            return [{"sessions": [], "not_found": [], "unserved": params["session_ids"]}]

    for reader, code in ((Gone, "session_not_found"), (Silent, "session_unanswered"), (Stuck, "no_progress")):
        with pytest.raises(findings_read.ReadError, match=code):
            findings_read.read_in_session(Named(runs[0]), reader({}), DAY, DAY, "code-review")
    capsys.readouterr()
    conflicted = [_listed(1, derivation_conflicted=True), _listed(2)]
    content = Content(rows_by)
    findings_read.read_in_session(Named(*conflicted), content, DAY, DAY, "code-review")
    assert capsys.readouterr().err == "conflicted_runs=1\n"


def test_session_day_is_the_ids_time_prefix_as_identity_decodes_it() -> None:
    for day in ("1970-01-01", "2026-11-25", "2099-12-31"):
        sid = _session(5, day)
        assert findings_read.session_day(sid) == decode_time_prefix(sid).date() == findings_read.session_day(sid.lower())
