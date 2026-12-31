"""persona_runs_window (rec-6201) over an in-memory telemetry catalog (full tier): persona filter, child-session grain, keys
without content in the content reader's order, run-session token sums, the window basis and handler serialization."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_event_reads as ev  # noqa: E402
from src.common.ducklake_content_read_verbs import CONTENT_READS  # noqa: E402
from src.lambdas.ducklake_telemetry_reader import handler  # noqa: E402
from src.telemetry.identity import derive_entity_key  # noqa: E402
from tests.fixtures import telemetry_read_db as db  # noqa: E402

pytestmark = pytest.mark.unit

_TENANT = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_REAL = "01BRZ3NDEKTSV4RRFFQ69G5FBW"
_DRILL = "01BRZ3NDEKTSV4RRFFQ69G5FBX"
_START = datetime.fromisoformat("2026-09-25T10:00:00+00:00")
_LITE_CR, _LITE_PC = _START + timedelta(minutes=1), _START + timedelta(minutes=2)
_PARAMS = {"day_from": "2026-09-25", "day_to": "2026-09-25"}


def _sid(name: str, start: datetime = _START, project: str = _REAL) -> str:
    return derive_entity_key("telemetry_sessions:session_id", _TENANT, project, name, start)


def _at(second: int, start: datetime = _START) -> datetime:
    return start + timedelta(seconds=second)


def _row(session: str, name: str, second: int, start: datetime, project: str, producer: str, **extra: Any) -> dict[str, Any]:
    extra.setdefault("source_ordinal", second)
    return db.base_row(
        producer=producer,
        project_id=project,
        session_id=session,
        session_started_at=start,
        event_id=f"ev-{session[-6:]}-{name}",
        event_timestamp=_at(second, start),
        **extra,
    )


def _session(
    con: Any,
    name: str,
    producer: str,
    persona: str | None,
    *,
    parent: str | None = None,
    root_start: datetime = _START,
    project: str = _REAL,
    model_calls: int = 1,
) -> str:
    sid = _sid(name, root_start, project)
    parent_id = _sid(parent, root_start, project) if parent else None
    row = lambda tag, sec, **kw: _row(sid, tag, sec, root_start, project, producer, **kw)  # noqa: E731
    db.insert_rows(
        con,
        "telemetry_sessions",
        [row("open", 1, event_kind="open", parent_session_id=parent_id, harness_session_key=f"hk-{name}", branch=f"b-{name}")],
    )
    if persona:
        db.insert_rows(
            con,
            "telemetry_agents",
            [
                row("a-open", 2, event_kind="open", agent_run_id=f"run-{name}", agent_type=persona, model="m-1"),
                row("a-close", 9, event_kind="close", agent_run_id=f"run-{name}", agent_type=persona, outcome="success"),
            ],
        )
    calls = [
        row(f"m{i}", 3 + i, event_kind="close", observation_id=f"obs-{name}-{i}", observation_type="model_call", model="m-1",
            tokens_input=10, tokens_output=5, tokens_cache_read=1, tokens_cache_creation=2)
        for i in range(model_calls)
    ]  # fmt: skip
    db.insert_rows(con, "telemetry_observations", calls)
    return sid


def _transcripts(
    con: Any, name: str, producer: str, refs: list[tuple[str, int | None, str]], root_start: datetime = _START
) -> None:
    sid = _sid(name, root_start)
    rows = [
        _row(sid, f"t{i}", 20, root_start, _REAL, producer, event_kind="close", purpose=purpose, origin="agent",
             source_ordinal=ordinal, external_ref=ref, content="SECRET", content_uri="s3://x", content_sha256="ab")
        for i, (ref, ordinal, purpose) in enumerate(refs)
    ]  # fmt: skip
    db.insert_rows(con, "telemetry_transcripts", rows)


def _catalog() -> Any:
    con = db.open_memory_catalog()
    db.insert_projects(
        con,
        [
            {"project_id": _REAL, "tenant_id": _TENANT, "project_ref": "example/real", "purpose": "real"},
            {"project_id": _DRILL, "tenant_id": _TENANT, "project_ref": "example/drill", "purpose": "drill"},
        ],
    )
    _session(con, "lite-cr", "litellm", "code-review", root_start=_LITE_CR)
    _session(con, "lite-pc", "litellm", "plan-critique", root_start=_LITE_PC)
    _session(con, "root", "claude_code", None)
    _session(con, "child-cr", "claude_code", "code-review", parent="root", model_calls=2)
    _session(con, "child-pc", "claude_code", "plan-critique", parent="root")
    _session(con, "child-plain", "claude_code", None, parent="root")
    _transcripts(con, "lite-cr", "litellm", [("r#0", 1, "prompt"), ("r#1", 2, "response")], _LITE_CR)
    _transcripts(
        con, "child-cr", "claude_code", [("s#1/full", 5, "response"), ("s#0", None, "prompt"), ("s#1", 5, "response")]
    )
    _transcripts(con, "child-plain", "claude_code", [("p#0", 1, "prompt")])
    return con


def _runs(con: Any, persona: str, **over: str) -> list[dict[str, Any]]:
    return ev.execute(con, verb="persona_runs_window", params={"persona": persona, **_PARAMS, **over})


def _keys(con: Any, session_id: str) -> list[dict[str, Any]]:
    return ev.execute(con, verb="session_transcript_keys", params={"session_id": session_id})


def test_persona_filter_returns_only_that_persona() -> None:
    con = _catalog()
    rows = _runs(con, "code-review")
    assert sorted((r["producer"], r["persona"]) for r in rows) == [("claude_code", "code-review"), ("litellm", "code-review")]
    assert not [r for r in rows if r["persona"] == "plan-critique"]
    assert len(_runs(con, "all")) == 4


def test_runs_carry_their_tenant_and_project_ids() -> None:
    con = _catalog()
    _session(con, "drill-cr", "litellm", "code-review", project=_DRILL)
    rows = _runs(con, "all")
    assert {r["producer"] for r in rows} == {"claude_code", "litellm"}
    assert {(r["tenant_id"], r["project_id"]) for r in rows} == {(_TENANT, _REAL)}


def test_claude_code_run_reads_its_child_session_only() -> None:
    con = _catalog()
    (row,) = [r for r in _runs(con, "code-review") if r["producer"] == "claude_code"]
    assert row["session_id"] == _sid("child-cr") and row["root_session_id"] == _sid("root")
    keys = _keys(con, row["session_id"])
    assert {k["event_id"][3:9] for k in keys} == {_sid("child-cr")[-6:]}
    assert row["transcript_row_count"] == len(keys) == 3
    (lite,) = [r for r in _runs(con, "code-review") if r["producer"] == "litellm"]
    assert lite["session_id"] == lite["root_session_id"] == _sid("lite-cr", _LITE_CR)


def test_transcript_keys_carry_no_content() -> None:
    con = _catalog()
    rows = _runs(con, "all")
    assert not [c for r in rows for c in r if "content" in c]
    keys = [k for r in rows for k in _keys(con, r["session_id"])]
    assert keys and not [n for k in keys for n in k if "content" in n]


def test_transcript_keys_follow_session_transcript_order() -> None:
    con = _catalog()
    (row,) = [r for r in _runs(con, "code-review") if r["producer"] == "claude_code"]
    entry = CONTENT_READS["session_transcript_masked"]
    served = ev.execute_entry(con, entry, {"session_id": _sid("root"), "offset": 0, "max_rows": 100})
    expected = [(r["producer"], r["event_id"], r["parser_version"]) for r in served if r["session_id"] == _sid("child-cr")]
    keys = _keys(con, row["session_id"])
    assert expected and [(k["producer"], k["event_id"], k["parser_version"]) for k in keys] == expected
    assert keys[0]["purpose"] == "prompt" and not any(k["conflicted"] for k in keys)


def test_tokens_sum_the_run_sessions_model_calls() -> None:
    con = _catalog()
    (row,) = [r for r in _runs(con, "code-review") if r["producer"] == "claude_code"]
    assert (row["model_call_count"], row["tokens_input_total"], row["tokens_output_total"]) == (2, 20, 10)
    twin = db.base_row(
        producer="litellm", project_id=_REAL, session_id=_sid("child-cr"), session_started_at=_START, event_id="ev-twin",
        event_kind="close", event_timestamp=_at(30), source_ordinal=30, observation_id="obs-child-cr-0",
        observation_type="model_call", model="m-1", tokens_input=99, tokens_output=99,
    )  # fmt: skip
    db.insert_rows(con, "telemetry_observations", [twin])
    (again,) = [r for r in _runs(con, "code-review") if r["producer"] == "claude_code"]
    assert (again["model_call_count"], again["tokens_input_total"]) == (2, 20)


def test_window_is_the_root_start_day_and_real_projects_only() -> None:
    con = _catalog()
    yesterday = _START - timedelta(days=1)
    _session(con, "old-cr", "litellm", "code-review", root_start=yesterday)
    _session(con, "drill-cr", "litellm", "code-review", project=_DRILL)
    ids = {r["session_id"] for r in _runs(con, "code-review")}
    assert _sid("old-cr", yesterday) not in ids and _sid("drill-cr", project=_DRILL) not in ids
    assert _sid("old-cr", yesterday) in {r["session_id"] for r in _runs(con, "code-review", day_from="2026-09-24")}


def test_rows_survive_the_reader_handler_serialization() -> None:
    con = _catalog()
    body = handler.action_named_read({"verb": "persona_runs_window", "params": {"persona": "all", **_PARAMS}}, con)
    json.dumps(body)
    keyed = [
        handler.action_named_read({"verb": "session_transcript_keys", "params": {"session_id": r["session_id"]}}, con)
        for r in body["rows"]
    ]
    json.dumps(keyed)
    keys = [k for answer in keyed for k in answer["rows"]]
    assert keys and all(isinstance(k["event_timestamp"], str) for k in keys)


def _transcript(session: str, name: str, **extra: Any) -> dict[str, Any]:
    extra.setdefault("parser_version", 1)
    return _row(session, name, 20, _START, _REAL, extra.pop("producer", "claude_code"), event_kind="close",
                purpose="response", origin="agent", **extra)  # fmt: skip


def test_transcript_row_count_equals_the_sessions_keys() -> None:
    con = _catalog()
    child, plain = _sid("child-cr"), _sid("child-pc")
    retired = _transcript(child, "t0", parser_version=0, content_sha256="ab", external_ref="s#1/full")
    repeat = _transcript(child, "t1", source_ordinal=None, content_sha256="ab", external_ref="s#0")
    shared = [_transcript(s, "x", content_sha256="ab") for s in (child, plain)]
    for row in shared:
        row["event_id"] = "ev-shared"
    db.insert_rows(con, "telemetry_transcripts", [retired, repeat, *shared])
    runs = {r["session_id"]: r for r in _runs(con, "all")}
    for session_id, run in runs.items():
        assert run["transcript_row_count"] == len(_keys(con, session_id))
    assert runs[plain]["transcript_row_count"] == 1
    assert "ev-shared" in {k["event_id"] for k in _keys(con, child)}
    conflict = _transcript(plain, "x", content_sha256="cd")
    conflict["event_id"] = "ev-shared"
    db.insert_rows(con, "telemetry_transcripts", [conflict])
    assert [(k["event_id"], k["conflicted"]) for k in _keys(con, plain)] == [("ev-shared", True)]
    assert not any(k["conflicted"] for k in _keys(con, _sid("lite-pc", _LITE_PC)))


def test_listing_size_does_not_grow_with_transcript_rows() -> None:
    con = _catalog()
    before = len(
        json.dumps(
            handler.action_named_read({"verb": "persona_runs_window", "params": {"persona": "all", **_PARAMS}}, con)["rows"]
        )
    )
    child = _sid("child-cr")
    db.insert_rows(con, "telemetry_transcripts", [_transcript(child, f"g{i}", content_sha256="ab") for i in range(50)])
    after = len(
        json.dumps(
            handler.action_named_read({"verb": "persona_runs_window", "params": {"persona": "all", **_PARAMS}}, con)["rows"]
        )
    )
    assert after - before < 16
