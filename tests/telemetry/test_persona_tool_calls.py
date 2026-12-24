"""persona_tool_calls_window (rec-6438) over an in-memory telemetry catalog (full tier): per-run tool counts from metadata,
NULL counts for a producer that did not record tool calls."""

from __future__ import annotations

from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_event_read_verbs as verbs  # noqa: E402
from src.common import ducklake_event_reads as ev  # noqa: E402
from src.turn_capture import litellm_producer  # noqa: E402
from tests.fixtures import telemetry_read_db as db  # noqa: E402
from tests.telemetry import test_transcripts_by_persona as base  # noqa: E402

pytestmark = pytest.mark.unit


def _call(sid: str, producer: str, name: str, obs: str, kind: str, second: int, **extra: Any) -> dict[str, Any]:
    return db.base_row(
        producer=producer,
        project_id=base._REAL,
        session_id=sid,
        session_started_at=base._START,
        event_id=f"ev-{sid[-6:]}-{obs}-{kind}-{second}",
        event_timestamp=base._at(second),
        source_ordinal=second,
        event_kind=kind,
        observation_id=obs,
        observation_type="tool_call",
        name=name,
        **extra,
    )


def _catalog() -> Any:
    con = db.open_memory_catalog()
    db.insert_projects(
        con, [{"project_id": base._REAL, "tenant_id": base._TENANT, "project_ref": "example/real", "purpose": "real"}]
    )
    cc = base._session(con, "cc", "claude_code", "code-review")
    old = base._session(con, "old", "litellm", "code-review")
    new = base._session(con, "new", "litellm", "code-review")
    other = base._session(con, "other", "otherproducer", "code-review")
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
    rows = ev.execute(con, verb=verb, params={"persona": "all", **base._PARAMS})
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
