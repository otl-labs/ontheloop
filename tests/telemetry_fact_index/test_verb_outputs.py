"""Declared verb outputs: every verb has them and the content declarations match what masked.py returns."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from scripts.telemetry_fact_index import project
from scripts.telemetry_fact_index.verb_outputs import DECLARED_CONTENT_VERBS, declared_outputs
from src.common.ducklake_content_read_verbs import CONTENT_READS
from src.common.ducklake_event_read_verbs import EVENT_READS
from src.lambdas.ducklake_telemetry_content_reader import masked

REPO = Path(__file__).resolve().parents[2]


def _stub_row(**extra: Any) -> dict[str, Any]:
    row = {
        "session_id": "s",
        "producer": "claude_code",
        "event_id": "e",
        "parser_version": 1,
        "event_timestamp": "2026-01-01T00:00:00Z",
        "purpose": "tool_input",
        "origin": "tool",
        "content_bytes": 2,
        "content_sha256": "0" * 64,
        "content_omitted_reason": None,
        "content": "hi",
        "content_uri": None,
        "total_rows": 1,
        "conflicted_grain_keys": [],
        "compared_versions": 1,
    }
    row.update(extra)
    return row


def test_every_registered_verb_has_declared_outputs() -> None:
    outputs = declared_outputs()
    assert set(outputs) == set(EVENT_READS) | set(CONTENT_READS)
    assert all(o.columns for o in outputs.values())


def test_content_declarations_equal_what_masked_returns() -> None:
    values = {"offset": 0, "max_bytes": 100}
    rows, _ = masked.serve_row([_stub_row()], values)
    assert set(rows[0]) == set(DECLARED_CONTENT_VERBS["transcript_row_masked"])
    envelope, _ = masked.serve_session([_stub_row()], {"offset": 0}, True, None)
    declared = set(DECLARED_CONTENT_VERBS["session_transcript_masked"])
    assert set(envelope[0]) | set(envelope[0]["rows"][0]) == declared


def test_no_content_verb_serves_content_uri() -> None:
    for verb, columns in DECLARED_CONTENT_VERBS.items():
        assert "content_uri" not in columns, verb
    rows = project(REPO)
    uri = [r for r in rows if r.address == "telemetry_transcripts.content_uri"]
    assert all(not any(s.masked for s in r.serving) for r in uri)


@pytest.fixture(scope="module")
def real_rows() -> dict[str, Any]:
    return {r.address: r for r in project(REPO)}


def test_session_transcript_masked_serves_digest_and_skill_facts(real_rows: dict[str, Any]) -> None:
    for address in (
        "telemetry_transcripts.content_sha256[purpose=tool_input]",
        "telemetry_transcripts.content#skill[purpose=tool_input]",
    ):
        verbs = {s.verb: s for s in real_rows[address].serving}
        assert verbs["session_transcript_masked"].masked is True


def test_next_offset_is_a_verb_only_row(real_rows: dict[str, Any]) -> None:
    assert real_rows["verb:session_transcript_masked.next_offset"].kind == "verb_only"
    assert "verb:session_transcript_masked.text" not in real_rows


def test_slice_declarations_equal_what_serve_slice_returns() -> None:
    from src.lambdas.ducklake_telemetry_content_reader import slice as sl

    row = {
        "session_id": "S",
        "producer": "claude_code",
        "event_id": "E1",
        "parser_version": 3,
        "event_timestamp": "2026-12-01T00:00:00+00:00",
        "purpose": "response",
        "origin": "assistant",
        "content": "hi",
        "content_uri": None,
        "content_sha256": "0" * 64,
        "content_bytes": 2,
        "content_omitted_reason": None,
        "step": 1,
        "total_steps": 1,
        "conflicted_grain_keys": [],
    }
    (envelope,), _ = sl.serve_slice([row], {"max_row_bytes": 4096, "max_bytes": 32768}, None)
    declared = set(DECLARED_CONTENT_VERBS["transcript_slice_masked"])
    assert set(envelope) | set(envelope["rows"][0]) == declared
    assert next(iter(envelope["rows"][0])) == "step"
    assert declared.isdisjoint({"content_uri", "content"})


def test_search_declarations_equal_what_serve_search_returns() -> None:
    from src.lambdas.ducklake_telemetry_content_reader import search

    row = _stub_row(content="needle", step=1, total_rows=1)
    values = {"pattern": "needle", "case_insensitive": False, "max_hits": 20, "snippet_bytes": 200, "from_row": 0}
    (envelope,), _ = search.serve_search([row], values, None)
    declared = set(DECLARED_CONTENT_VERBS["transcript_search_masked"])
    assert set(envelope) | set(envelope["hits"][0]) == declared
    assert declared.isdisjoint({"content_uri", "content"})


def test_window_search_declarations_equal_what_serve_window_search_returns() -> None:
    from src.lambdas.ducklake_telemetry_content_reader import window_search

    stamp = datetime(2026, 12, 20, tzinfo=timezone.utc)
    row = {
        "unsearched_objects": 0,
        "conflicted_grain_keys": [],
        "session_id": "S",
        "producer": "claude_code",
        "event_id": "E1",
        "parser_version": 3,
        "event_timestamp": stamp,
        "source_ordinal": 0,
        "purpose": "response",
        "flagged": False,
        "clean_matches": 1,
        "content": "needle",
    }
    values = {"pattern": "needle", "fold": False, "max_sessions": 5, "snippet_bytes": 100}
    values.update(part_from=stamp, part_to=stamp + timedelta(days=1))
    (envelope,), _ = window_search.serve_window_search(lambda day: [row], values, lambda: 0.0)
    declared = set(DECLARED_CONTENT_VERBS["transcript_window_search_masked"])
    session = envelope["sessions"][0]
    assert set(envelope) | set(session) | set(session["hits"][0]) == declared
    assert declared.isdisjoint({"content_uri", "content"})


def test_last_rows_declarations_equal_what_serve_last_rows_returns() -> None:
    from src.lambdas.ducklake_telemetry_content_reader import last_rows

    row = _stub_row(purpose="response", origin="agent", stored=True)
    values = {"session_ids": ["s"], "last_rows": 4}
    (envelope,), _ = last_rows.serve_last_rows([row], values, None)
    declared = set(DECLARED_CONTENT_VERBS["transcript_last_rows_masked"])
    session = envelope["sessions"][0]
    assert set(envelope) | set(session) | set(session["rows"][0]) == declared
    assert declared.isdisjoint({"content_uri", "content", "content_sha256", "step"})
