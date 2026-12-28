"""transcript_search_masked over a real DuckDB golden catalog (full tier): masked-only matching and exact offsets."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

from src.common import ducklake_event_reads as ev  # noqa: E402
from src.common.ducklake_content_read_verbs import CONTENT_READS, search_values  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import masked, search  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import slice as slicing  # noqa: E402
from tests.fixtures import telemetry_golden_chain as chain  # noqa: E402
from tests.fixtures import telemetry_read_db as db  # noqa: E402

pytestmark = pytest.mark.unit

_ENTRY = CONTENT_READS["transcript_search_masked"]
_TOKEN = "ghp_" + "e" * 40
_PLANTED = "01ARZ3NDEKTSV4RRFFQ69G5FC0"
_OUTPUT = "01ARZ3NDEKTSV4RRFFQ69G5FC1"


@contextmanager
def _planted() -> Iterator[tuple[Any, str]]:
    with chain.loaded("corpus:close_cancelled_mid_stream", True) as (con, rows, ids):
        template = next(
            r for r in rows["telemetry_transcripts"] if r["session_id"] == ids["root"] and r["purpose"] == "response"
        )
        new = [
            dict(
                template,
                event_id=eid,
                external_ref=ref,
                purpose=purpose,
                content=text,
                content_bytes=len(text.encode("utf-8")),
                source_ordinal=9000,
            )
            for eid, ref, purpose, text in (
                (_PLANTED, "p#0", "response", f"\u00e9 quokka-marker token {_TOKEN} quokka-marker"),
                (_OUTPUT, "p#1/full", "tool_output", "quokka-marker in tool output"),
            )
        ]
        db.insert_rows(con, "telemetry_transcripts", new)
        yield con, ids["root"]


def _search(con: Any, session_id: str, pattern: str, **over: Any) -> dict[str, Any]:
    params = {"session_id": session_id, "pattern": pattern, **over}
    values = search_values(ev.bind_values(_ENTRY, params), params)
    rows = ev.execute_entry(con, _ENTRY, {**params, "purposes": values["purposes"], "from_row": values["from_row"]})
    (envelope,), _ = search.serve_search(rows, values, None)
    return envelope


def test_search_matches_masked_text_only() -> None:
    with _planted() as (con, root):
        for raw in (_TOKEN, "e" * 12):
            hidden = _search(con, root, raw)
            assert hidden["counts"]["total"] == 0 and hidden["hits"] == [] and hidden["complete"] is True
        found = _search(con, root, "quokka-marker token")
        (hit,) = found["hits"]
        assert hit["event_id"] == _PLANTED and "[REDACTED:GITHUB_TOKEN]" in hit["snippet"]
        assert _TOKEN not in str(found) and found["total_rows"] > 1 and found["conflicts"] == []


def test_hit_round_trips_to_row_and_slice() -> None:
    pattern = "quokka-marker"
    with _planted() as (con, root):
        hits = _search(con, root, pattern)["hits"]
        assert len(hits) == 2 and {h["event_id"] for h in hits} == {_PLANTED}
        row_entry = CONTENT_READS["transcript_row_masked"]
        for hit in hits:
            params = {k: hit[k] for k in ("session_id", "producer", "event_id", "parser_version")}
            params.update(offset=hit["offset"], max_bytes=len(pattern))
            (envelope,), _ = masked.serve_row(ev.execute_entry(con, row_entry, params), ev.bind_values(row_entry, params))
            assert base64.b64decode(envelope["data"]) == pattern.encode()
            assert envelope["masked_sha256"] == hit["masked_sha256"]
        slice_entry = CONTENT_READS["transcript_slice_masked"]
        params = {"session_id": root, "around_event_id": hits[0]["event_id"], "radius": 0}
        rows = ev.execute_entry(con, slice_entry, params)
        (sliced,), _ = slicing.serve_slice(rows, ev.bind_values(slice_entry, params), None)
        assert {r["step"] for r in sliced["rows"] if r["event_id"] == _PLANTED} == {hits[0]["step"]}


def test_counts_only_and_purposes_filter() -> None:
    with _planted() as (con, root):
        full = _search(con, root, "quokka-marker")
        counted = _search(con, root, "quokka-marker", max_hits=0)
        assert counted["hits"] == [] and counted["counts"] == full["counts"] and full["counts"]["total"] == 2
        named = _search(con, root, "quokka-marker", purposes=["tool_output"])
        assert [h["event_id"] for h in named["hits"]] == [_OUTPUT] and named["counts"]["total"] == 1
        past = _search(con, root, "quokka-marker", from_row=10_000)
        assert past["counts"]["total"] == 0 and past["total_rows"] == full["total_rows"] and past["complete"] is True
