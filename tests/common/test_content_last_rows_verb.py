"""transcript_last_rows_masked over a real DuckDB catalog built from the golden corpus (full tier)."""

from __future__ import annotations

from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_event_reads as ev  # noqa: E402
from src.common.ducklake_content_read_verbs import CONTENT_READS, LAST_ROWS_SESSIONS_MAX  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import last_rows, window_search  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import slice as sl  # noqa: E402
from tests.common.test_content_window_search import _catalog, _row, _sid  # noqa: E402
from tests.fixtures import telemetry_golden_chain as chain  # noqa: E402
from tests.fixtures.turn_capture_corpus import case_names  # noqa: E402

pytestmark = pytest.mark.unit

_ENTRY, _SLICE = CONTENT_READS[last_rows.VERB], CONTENT_READS["transcript_slice_masked"]
_TREES = [f"corpus:{n.removesuffix('.json')}" for n in case_names()] + [f"verification:{n}" for n in chain.verification.TREES]
_OWN = {"from_step": 0, "purposes": ["response", "tool_input"], "max_row_bytes": 1_000_000, "max_bytes": 5_000_000}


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
    clash, clean, silent, unknown = (_sid(0, n) for n in (4, 5, 6, 7))
    rows = [
        _row(0, 4, 0, "one text"),
        _row(0, 4, 0, "another text"),
        _row(0, 5, 0, "clean"),
        _row(0, 6, 0, "ask", origin="user"),
    ]
    envelope = _served(_catalog(rows), [clash, unknown, clean, silent], 4)
    assert envelope["not_found"] == [unknown] and envelope["unserved"] == []
    assert [(s["session_id"], len(s["rows"]), len(s["conflicts"])) for s in envelope["sessions"]] == [
        (clash, 1, 1),
        (clean, 1, 0),
        (silent, 0, 0),
    ]
    twin = _row(0, 5, 0, "one text", event_id=rows[0]["event_id"])
    envelope = _served(_catalog([rows[0], twin]), [clash, clean], 4)
    assert [len(s["conflicts"]) for s in envelope["sessions"]] == [1] and envelope["not_found"] == [clean]
