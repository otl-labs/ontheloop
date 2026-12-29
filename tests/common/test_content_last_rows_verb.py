"""transcript_last_rows_masked over a real DuckDB catalog built from the golden corpus (full tier)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_event_reads as ev  # noqa: E402
from src.common.ducklake_content_read_verbs import CONTENT_READS, LAST_ROWS_SESSIONS_MAX  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import last_rows, window_search  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import slice as sl  # noqa: E402
from src.telemetry.identity import _assemble_ulid  # noqa: E402
from tests.fixtures import telemetry_golden_chain as chain  # noqa: E402
from tests.fixtures import telemetry_read_db as db  # noqa: E402
from tests.fixtures.turn_capture_corpus import case_names  # noqa: E402

pytestmark = pytest.mark.unit

_ENTRY, _SLICE = CONTENT_READS[last_rows.VERB], CONTENT_READS["transcript_slice_masked"]
_TREES = [f"corpus:{n.removesuffix('.json')}" for n in case_names()] + [f"verification:{n}" for n in chain.verification.TREES]
_OWN = {"from_step": 0, "purposes": ["response", "tool_input"], "max_row_bytes": 1_000_000, "max_bytes": 5_000_000}

_PROJECT = "01BRZ3NDEKTSV4RRFFQ69G5FBW"
_STARTED = datetime(2026, 12, 18, 1, tzinfo=timezone.utc)


def _sid(n: int) -> str:
    return _assemble_ulid(int(_STARTED.timestamp() * 1000), n.to_bytes(10, "big"))


def _row(n: int, text: str, **over: Any) -> dict[str, Any]:
    return db.base_row(
        **{
            "project_id": _PROJECT,
            "session_id": _sid(n),
            "session_started_at": _STARTED,
            "event_id": f"{n}".rjust(26, "0"),
            "event_timestamp": _STARTED + timedelta(seconds=1),
            "source_ordinal": 0,
            "purpose": "response",
            "origin": "agent",
            "content": text,
            "content_bytes": len(text.encode("utf-8")),
            "content_sha256": f"{n}{len(text)}".rjust(64, "0"),
            **over,
        }
    )


def _catalog(rows: list[dict[str, Any]]) -> Any:
    con = db.open_memory_catalog()
    db.insert_projects(con, [{"project_id": _PROJECT, "purpose": "real"}])
    db.insert_rows(con, "telemetry_transcripts", rows)
    return con


def _sliced(con: Any, session: str, wanted: int) -> list[dict[str, Any]]:
    params = {"session_id": session, **_OWN}
    (envelope,), _ = sl.serve_slice(ev.execute_entry(con, _SLICE, params), ev.bind_values(_SLICE, params), None)
    own = [{k: v for k, v in r.items() if k != "step"} for r in envelope["rows"] if r["origin"] == "agent"]
    return own[-wanted:]


def _served(con: Any, sessions: list[str], wanted: int) -> dict[str, Any]:
    values = last_rows.last_rows_values(_ENTRY, {"session_ids": sessions, "last_rows": wanted})
    (envelope,), _ = last_rows.serve_last_rows(window_search.run_bound(con, _ENTRY, values), values, None)
    return envelope


def test_last_rows_equal_each_sessions_own_slice() -> None:
    served = 0
    for tree in _TREES:
        with chain.loaded(tree, True) as (con, _rows, ids):
            every = sorted(set(ids.values()))
            for at in range(0, len(every), LAST_ROWS_SESSIONS_MAX):
                sessions = every[at : at + LAST_ROWS_SESSIONS_MAX]
                for wanted in (1, 4):
                    envelope = _served(con, sessions, wanted)
                    assert envelope["unserved"] == envelope["not_found"] == []
                    assert [s["session_id"] for s in envelope["sessions"]] == sessions
                    for session in envelope["sessions"]:
                        assert session["rows"] == _sliced(con, session["session_id"], wanted), (tree, session["session_id"])
                        served += len(session["rows"])
    assert served > 0


def test_unknown_sessions_and_conflicted_keys_are_named_per_session() -> None:
    clash, clean, silent, unknown = (_sid(n) for n in (4, 5, 6, 7))
    rows = [
        _row(4, "one text"),
        _row(4, "another text"),
        _row(5, "clean"),
        _row(6, "ask", origin="user"),
    ]
    envelope = _served(_catalog(rows), [clash, unknown, clean, silent], 4)
    assert envelope["not_found"] == [unknown] and envelope["unserved"] == []
    assert [(s["session_id"], len(s["rows"]), len(s["conflicts"])) for s in envelope["sessions"]] == [
        (clash, 1, 1),
        (clean, 1, 0),
        (silent, 0, 0),
    ]
    # Stored later than rows[0], so rows[0] is the defined survivor of the shared key (R5b keeps the earliest).
    twin = _row(5, "one text", event_id=rows[0]["event_id"], created_timestamp="2026-12-28T00:00:00+00:00")
    envelope = _served(_catalog([rows[0], twin]), [clash, clean], 4)
    assert [len(s["conflicts"]) for s in envelope["sessions"]] == [1] and envelope["not_found"] == [clean]
