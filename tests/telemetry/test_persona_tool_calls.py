"""persona_tool_calls_window (rec-6438) over an in-memory telemetry catalog (full tier): per-run tool counts from metadata,
NULL counts for a producer that did not record tool calls."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_event_read_verbs as verbs  # noqa: E402
from src.common import ducklake_event_reads as ev  # noqa: E402
from src.telemetry.identity import derive_entity_key  # noqa: E402
from src.turn_capture import litellm_producer  # noqa: E402
from tests.fixtures import telemetry_read_db as db  # noqa: E402

pytestmark = pytest.mark.unit

_TENANT = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_PROJECT = "01BRZ3NDEKTSV4RRFFQ69G5FBW"
_START = datetime.fromisoformat("2026-09-25T10:00:00+00:00")
_PARAMS = {"day_from": "2026-09-25", "day_to": "2026-09-25"}


def _row(sid: str, name: str, second: int, producer: str, **extra: Any) -> dict[str, Any]:
    return db.base_row(
        producer=producer,
        project_id=_PROJECT,
        session_id=sid,
        session_started_at=_START,
        event_id=f"ev-{sid[-6:]}-{name}",
        event_timestamp=_START + timedelta(seconds=second),
        source_ordinal=second,
        **extra,
    )


def _session(con: Any, name: str, producer: str) -> str:
    """One session holding one code-review agent run."""
    sid = derive_entity_key("telemetry_sessions:session_id", _TENANT, _PROJECT, name, _START)
    db.insert_rows(con, "telemetry_sessions", [_row(sid, "open", 1, producer, event_kind="open", harness_session_key=name)])
    agent = {"agent_run_id": f"run-{name}", "agent_type": "code-review"}
    runs = [_row(sid, "a-open", 2, producer, event_kind="open", **agent)]
    db.insert_rows(con, "telemetry_agents", [*runs, _row(sid, "a-close", 9, producer, event_kind="close", **agent)])
    return sid


def _call(sid: str, producer: str, name: str, obs: str, kind: str, second: int, **extra: Any) -> dict[str, Any]:
    fields = {"event_kind": kind, "observation_id": obs, "observation_type": "tool_call", "name": name, **extra}
    return db.base_row(
        producer=producer,
        project_id=_PROJECT,
        session_id=sid,
        session_started_at=_START,
        event_id=f"ev-{sid[-6:]}-{obs}-{kind}-{second}",
        event_timestamp=_START + timedelta(seconds=second),
        source_ordinal=second,
        **fields,
    )


def _catalog() -> Any:
    con = db.open_memory_catalog()
    db.insert_projects(con, [{"project_id": _PROJECT, "tenant_id": _TENANT, "project_ref": "example/real", "purpose": "real"}])
    cc = _session(con, "cc", "claude_code")
    old = _session(con, "old", "litellm")
    new = _session(con, "new", "litellm")
    other = _session(con, "other", "otherproducer")
    rows = [
        _call(cc, "claude_code", "Bash", "b1", "open", 10),
        _call(cc, "claude_code", "Bash", "b1", "open", 11),
        _call(cc, "claude_code", "Bash", "b1", "close", 12, outcome="error"),
        _call(cc, "claude_code", "Bash", "b2", "open", 13),
        _call(cc, "claude_code", "Bash", "b2", "close", 14, outcome="ok"),
        _call(cc, "claude_code", "Skill", "s1", "open", 15),
        _call(old, "litellm", "read_tree", "o1", "open", 10),
        _call(other, "otherproducer", "Bash", "x1", "open", 10),
    ]
    db.insert_rows(con, "telemetry_observations", rows)
    for sid, version in ((old, 2), (new, 3)):
        for table in ("telemetry_sessions", "telemetry_observations", "telemetry_agents"):
            con.execute(f"UPDATE {db.ALIAS}.{table} SET parser_version = ? WHERE session_id = ?", [version, sid])
    return con


def _tools(con: Any, verb: str = "persona_tool_calls_window") -> dict[str, dict[str, Any]]:
    rows = ev.execute(con, verb=verb, params={"persona": "all", **_PARAMS})
    return {r["agent_run_id"]: r for r in rows}


def test_tool_counts_per_run_and_null_when_not_recorded() -> None:
    rows = _tools(_catalog())
    cc = rows["run-cc"]
    assert (cc["tool_calls_recorded"], cc["tool_call_count"], cc["tool_error_count"]) == (True, 3, 1)
    assert cc["tool_counts"] == [
        {"tool_name": "Bash", "call_count": 2, "error_count": 1},
        {"tool_name": "Skill", "call_count": 1, "error_count": 0},
    ]
    for unrecorded in ("run-old", "run-other"):
        row = rows[unrecorded]
        assert row["tool_calls_recorded"] is False
        assert (row["tool_call_count"], row["tool_error_count"], row["tool_counts"]) == (None, None, None)
    new = rows["run-new"]
    assert (new["tool_calls_recorded"], new["tool_call_count"], new["tool_error_count"], new["tool_counts"]) == (
        True,
        0,
        0,
        [],
    )


def test_tool_rows_match_the_persona_listing_runs() -> None:
    con = _catalog()
    assert sorted(_tools(con)) == sorted(_tools(con, "persona_runs_window"))


def test_litellm_tool_calls_from_matches_the_producer() -> None:
    assert verbs.EVENT_READS["persona_tool_calls_window"].data["litellm_tool_calls_from"] == 3
    assert litellm_producer.PARSER_VERSION >= 3
