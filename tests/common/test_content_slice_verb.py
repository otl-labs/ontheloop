"""transcript_slice_masked over a real DuckDB catalog built from the golden corpus (full tier)."""

from __future__ import annotations

from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_event_reads as ev  # noqa: E402
from src.common.ducklake_content_read_verbs import CONTENT_READS  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import masked  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import slice as sl  # noqa: E402
from src.sensitive_values import mask  # noqa: E402
from tests.fixtures import telemetry_golden_chain as chain  # noqa: E402
from tests.fixtures.turn_capture_corpus import case_names  # noqa: E402

pytestmark = pytest.mark.unit

_ENTRY = CONTENT_READS["transcript_slice_masked"]
_TREES = [f"corpus:{n.removesuffix('.json')}" for n in case_names()] + [f"verification:{n}" for n in chain.verification.TREES]
_CALL = ("thinking", "response", "tool_input")


def _slice(con: Any, session: str, **params: Any) -> list[dict[str, Any]]:
    return ev.execute_entry(con, _ENTRY, {"session_id": session, **params})


def _served(con: Any, session: str, **params: Any) -> dict[str, Any]:
    values = ev.bind_values(_ENTRY, {"session_id": session, **params})
    (envelope,), _ = sl.serve_slice(_slice(con, session, **params), values, None)
    return envelope


def _owned_calls(rows: dict[str, list[dict[str, Any]]], session: str) -> int:
    calls = {
        r["observation_id"]
        for r in rows["telemetry_observations"]
        if r["session_id"] == session and r["observation_type"] == "model_call"
    }
    owned = {
        r["observation_id"]
        for r in rows["telemetry_transcripts"]
        if r["session_id"] == session and r["purpose"] in _CALL and r["observation_id"] in calls
    }
    return len(owned)


def test_slice_last_k_turns_returns_masked_rows_in_order() -> None:
    with chain.loaded("verification:" + next(iter(chain.verification.TREES)), True) as (con, rows, ids):
        session = ids.get("root") or next(iter(ids.values()))
        whole = _slice(con, session, from_step=0)
        total = whole[0]["total_steps"]
        assert total >= 1
        got = _slice(con, session, last_steps=1)
        assert got and {r["step"] for r in got} == {total}
        want = [r for r in whole if r["step"] == total]
        assert [(r["event_id"], r["purpose"]) for r in got] == [(r["event_id"], r["purpose"]) for r in want]
        stored = {r["event_id"]: r["content"] for r in rows["telemetry_transcripts"] if r["session_id"] == session}
        envelope = _served(con, session, last_steps=1)
        for out in envelope["rows"]:
            raw = stored[out["event_id"]]
            assert out["text"] == (mask(raw, masked.PROFILE).text if raw is not None else None)


def test_step_count_equals_model_calls_owning_assistant_rows() -> None:
    checked = 0
    for tree in _TREES:
        with chain.loaded(tree, True) as (con, rows, ids):
            for session in set(ids.values()):
                found = _slice(con, session, from_step=0)
                if not found:
                    continue
                assert found[0]["total_steps"] == _owned_calls(rows, session), (tree, session)
                checked += 1
    assert checked > 0


def test_around_event_and_step_range_anchor() -> None:
    with chain.loaded("verification:" + next(iter(chain.verification.TREES)), True) as (con, _rows, ids):
        session = ids.get("root") or next(iter(ids.values()))
        whole = _slice(con, session, from_step=0)
        mid = next(r for r in whole if r["step"] >= 1)
        around = _slice(con, session, around_event_id=mid["event_id"], radius=0)
        assert {r["step"] for r in around} == {mid["step"]}
        assert mid["event_id"] in {r["event_id"] for r in around}
        ranged = _slice(con, session, from_step=mid["step"], to_step=mid["step"])
        assert [r["event_id"] for r in ranged] == [r["event_id"] for r in around]
        missing = _slice(con, session, around_event_id="01ARZ3NDEKTSV4RRFFQ69G5FAV")
        assert [r["event_id"] for r in missing] == [None] and missing[0]["total_steps"] == whole[0]["total_steps"]


def test_purposes_filter_and_tool_output_default() -> None:
    with chain.loaded("verification:" + next(iter(chain.verification.TREES)), True) as (con, _rows, ids):
        session = ids.get("root") or next(iter(ids.values()))
        default = _slice(con, session, from_step=0)
        assert "tool_output" not in {r["purpose"] for r in default}
        only = _slice(con, session, from_step=0, purposes=["response"])
        assert only and {r["purpose"] for r in only} == {"response"}
        everything = _slice(con, session, from_step=0, purposes=list(_ENTRY.list_params["purposes"]))
        assert len(everything) >= len(default)
