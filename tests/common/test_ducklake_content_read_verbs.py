"""Mirror tests for src/common/ducklake_content_read_verbs.py: entries, binds, window, version."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from src.common import ducklake_content_read_verbs as cv
from src.common import ducklake_event_reads as ev
from src.common.ducklake_event_read_verbs import EVENT_READS
from src.telemetry.identity import _assemble_ulid

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 10, 29, 12, tzinfo=timezone.utc)
_SID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
_EVENT = "01ARZ3NDEKTSV4RRFFQ69G5FAW"


def _ulid_at(when: datetime) -> str:
    return _assemble_ulid(int(when.timestamp() * 1000), bytes(10))


def test_registries_are_disjoint_and_hold_exactly_the_served_verbs() -> None:
    assert set(cv.CONTENT_READS) == {
        "transcript_row_masked",
        "session_transcript_masked",
        "transcript_slice_masked",
        "transcript_search_masked",
        "transcript_window_search_masked",
        "transcript_last_rows_masked",
    }
    assert set(cv.CONTENT_READS).isdisjoint(EVENT_READS)
    assert all("response" not in e.data for e in cv.CONTENT_READS.values())


def test_entry_params_bindings_and_ints() -> None:
    row, session = cv.CONTENT_READS["transcript_row_masked"], cv.CONTENT_READS["session_transcript_masked"]
    assert (row.binding, row.int_params) == ("session", ("parser_version", "offset", "max_bytes"))
    assert row.params == ("session_id", "producer", "event_id", "parser_version", "offset", "max_bytes")
    assert (session.binding, session.params, session.int_params) == (
        "tree",
        ("session_id", "offset", "max_rows"),
        ("offset", "max_rows"),
    )


def test_bind_values_accepts_exactly_the_params_and_binds_no_unknown_name() -> None:
    row, session = cv.CONTENT_READS["transcript_row_masked"], cv.CONTENT_READS["session_transcript_masked"]
    values = ev.bind_values(
        row, {"session_id": _SID, "producer": "p", "event_id": _EVENT, "parser_version": 3, "offset": 0, "max_bytes": 5}
    )
    assert set(values) == {
        "session_id",
        "part_from",
        "part_to",
        "producer",
        "event_id",
        "parser_version",
        "offset",
        "max_bytes",
    }
    assert ev.bind_values(session, {"session_id": _SID, "offset": 0, "max_rows": 10_000})["max_rows"] == 2000
    with pytest.raises(ev.EventReadInputError):
        ev.bind_values(session, {"session_id": _SID, "offset": 0, "max_rows": 1, "include_tool_output": True})


def test_rendered_sql_has_no_placeholder_and_binds_only_known_names() -> None:
    import re

    for entry in cv.CONTENT_READS.values():
        sql = ev.render_sql(entry)
        assert not re.findall(r"\{[a-z_]+\}", sql)
        assert set(re.findall(r"\$([a-z_]+)", sql)) <= {
            "session_id",
            "part_from",
            "part_to",
            "producer",
            "event_id",
            "parser_version",
            "offset",
            "max_bytes",
            "max_rows",
            "last_steps",
            "from_step",
            "to_step",
            "around_event_id",
            "radius",
            "purposes",
            "max_row_bytes",
            "from_row",
            "gate",
            "phrase",
            "fold",
            "producers",
            "session_ids",
            "last_rows",
        }
    search_sql = ev.render_sql(cv.CONTENT_READS["transcript_search_masked"])
    assert set(re.findall(r"\$([a-z_]+)", search_sql)) == {"session_id", "part_from", "part_to", "purposes", "from_row"}
    slice_sql = ev.render_sql(cv.CONTENT_READS["transcript_slice_masked"])
    assert set(re.findall(r"\$([a-z_]+)", slice_sql)) == {
        "session_id",
        "part_from",
        "part_to",
        "last_steps",
        "from_step",
        "to_step",
        "around_event_id",
        "radius",
        "purposes",
    }
    assert "external_ref" in ev.render_sql(cv.CONTENT_READS["session_transcript_masked"])


@pytest.mark.parametrize(("days", "inside"), [(89, True), (90, True), (91, False)])
def test_in_read_window_at_89_90_and_91_days(days: int, inside: bool) -> None:
    assert cv.in_read_window(_ulid_at(_NOW - timedelta(days=days)), _NOW) is inside


def test_content_read_version_is_stable_and_moves_with_the_sql() -> None:
    entry = cv.CONTENT_READS["transcript_row_masked"]
    version = cv.content_read_version(entry)
    assert version == cv.content_read_version(entry) and len(version) == 16
    assert cv.content_read_version(replace(entry, sql=entry.sql + " ")) == version
    assert cv.content_read_version(replace(entry, sql=entry.sql + " -- x")) != version
    assert cv.content_read_version(cv.CONTENT_READS["session_transcript_masked"]) != version


def test_tree_window_treats_naive_as_utc_and_utc_now_is_aware() -> None:
    assert cv.tree_in_read_window(datetime(2026, 10, 1), _NOW) is True
    assert cv.tree_in_read_window(_NOW - timedelta(days=cv.READ_WINDOW_DAYS + 1), _NOW) is False
    assert cv.tree_in_read_window(_NOW - timedelta(days=cv.READ_WINDOW_DAYS), _NOW) is True
    assert cv.utc_now().tzinfo is not None


def test_session_transcript_orders_by_the_declared_keys_in_order() -> None:
    sql = " ".join(cv.SESSION_TRANSCRIPT_SQL.split())
    page = sql.split("page AS (", 1)[1].split("), txt AS (", 1)[0]
    assert sql.endswith("ORDER BY page.rn") and f"row_number() OVER (ORDER BY {cv._TREE_ORDER}) AS rn" in page
    order_by = page.rsplit("ORDER BY ", 1)[1]
    keys = [
        "(tr.session_id = $session_id) DESC",
        "fe.first_ts",
        ", tr.session_id,",
        "tr.event_timestamp",
        "coalesce(tr.source_ordinal, -1)",
        "tr.external_ref LIKE '%/full'",
        "CASE tr.purpose WHEN 'prompt' THEN 0",
        "tr.producer",
        "tr.event_id",
        "tr.parser_version LIMIT $max_rows OFFSET $offset",
    ]
    cursor = 0
    for key in keys:
        found = order_by.find(key, cursor)
        assert found >= 0, key
        cursor = found + len(key)


def test_only_the_tree_read_leaves_the_text_out_until_its_page_is_known() -> None:
    late = [name for name, entry in cv.CONTENT_READS.items() if "x.* EXCLUDE (content)" in entry.sql]
    assert late == ["session_transcript_masked", "transcript_window_search_masked", "transcript_last_rows_masked"]
    assert not any("EXCLUDE (content)" in entry.sql for entry in EVENT_READS.values())
    before_page, after_page = cv.SESSION_TRANSCRIPT_SQL.split("), txt AS (", 1)
    assert "content," not in before_page.replace("EXCLUDE (content)", "").split("page AS (", 1)[1]
    assert "event_id IN (SELECT event_id FROM page)" in after_page


def test_slice_values_needs_exactly_one_anchor_and_bounded_caps() -> None:
    entry = cv.CONTENT_READS["transcript_slice_masked"]
    none = {"session_id": _SID}
    for params in (none, {**none, "last_steps": 2, "from_step": 1}, {**none, "last_steps": 1, "around_event_id": _EVENT}):
        with pytest.raises(ev.EventReadInputError):
            ev.bind_values(entry, params)
    for bad in (
        {"to_step": 3},
        {"last_steps": 1, "to_step": 3},
        {"from_step": 4, "to_step": 3},
        {"last_steps": 2, "radius": 1},
        {"around_event_id": _EVENT, "radius": 21},
        {"last_steps": 1, "max_row_bytes": 1_000_001},
        {"last_steps": 1, "max_bytes": 5_000_001},
        {"last_steps": 1, "max_bytes": 255},
        {"last_steps": 1, "max_row_bytes": 10},
        {"last_steps": 0},
        {"last_steps": 1, "purposes": []},
        {"last_steps": 1, "purposes": ["prompt", "prompt"]},
        {"last_steps": 1, "purposes": ["nope"]},
    ):
        with pytest.raises(ev.EventReadInputError) as caught:
            ev.bind_values(entry, {**none, **bad})
        assert "nope" not in str(caught.value)
    values = ev.bind_values(entry, {**none, "around_event_id": _EVENT})
    assert (values["radius"], values["max_row_bytes"], values["max_bytes"]) == (2, 4096, 32768)
    assert values["purposes"] == list(cv.DEFAULT_PURPOSES) and "tool_output" not in values["purposes"]
    assert ev.bind_values(entry, {**none, "last_steps": None, "from_step": 0})["last_steps"] is None
    assert ev.bind_values(entry, {**none, "last_steps": 3})["from_step"] is None


def test_search_values_defaults_and_refusals() -> None:
    entry = cv.CONTENT_READS["transcript_search_masked"]
    base = {"session_id": _SID, "pattern": "abc"}
    values = cv.search_values(ev.bind_values(entry, base), base)
    assert (values["pattern"], values["case_insensitive"], values["from_row"]) == ("abc", False, 0)
    assert (values["max_hits"], values["snippet_bytes"]) == (20, 200)
    assert values["purposes"] == list(cv.DEFAULT_PURPOSES)
    counts_only = {**base, "max_hits": 0, "case_insensitive": True}
    assert cv.search_values(ev.bind_values(entry, counts_only), counts_only)["max_hits"] == 0
    for bad in (
        {"pattern": 12345},
        {"pattern": "qz"},
        {"pattern": " q z "},
        {"pattern": "q\x00zzz"},
        {"pattern": "q" * 257},
        {"pattern": "qz\ud800qz"},
        {"case_insensitive": "yes-please"},
        {"max_hits": 201},
        {"snippet_bytes": 1001},
    ):
        params = {**base, **bad}
        with pytest.raises(ev.EventReadInputError) as caught:
            cv.search_values(ev.bind_values(entry, params), params)
        assert caught.value.param == next(iter(bad)) and str(next(iter(bad.values()))) not in str(caught.value)


def test_window_search_values_defaults_and_refusals() -> None:
    entry = cv.CONTENT_READS["transcript_window_search_masked"]
    now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
    base = {"day_from": "2026-12-16", "day_to": "2026-12-22", "pattern": "AbC"}

    def values_of(params: dict) -> dict:
        return cv.window_search_values(ev.bind_values(entry, params), params, now)

    values = values_of(base)
    assert (values["pattern"], values["phrase"], values["fold"]) == ("AbC", "AbC", False)
    assert (values["max_sessions"], values["snippet_bytes"], values["producers"]) == (50, 200, None)
    assert values["purposes"] == list(cv.DEFAULT_PURPOSES)
    assert values["part_from"].day == 16 and values["part_to"].day == 23
    folded = values_of({**base, "case_insensitive": True, "pattern": "AbC\u00c9", "producers": None})
    assert (folded["phrase"], folded["fold"]) == ("abc\u00c9", True)
    assert values_of({**base, "producers": ["litellm"], "max_sessions": 200})["producers"] == ["litellm"]
    for bad in (
        {"day_from": "2026-12-15"},
        {"day_to": "2026-12-23", "day_from": "2026-12-22"},
        {"day_from": "20261216"},
        {"pattern": "qz"},
        {"case_insensitive": "yes-please"},
        {"producers": "litellm"},
        {"producers": ["p" * 201]},
        {"purposes": ["nope"]},
        {"max_sessions": 201},
        {"snippet_bytes": 1001},
        {"extra": 1},
    ):
        with pytest.raises(ev.EventReadInputError) as caught:
            values_of({**base, **bad})
        assert caught.value.verb == "transcript_window_search_masked" and "yes-please" not in str(caught.value)
    assert cv.day_in_read_window(now - timedelta(days=90), now) and not cv.day_in_read_window(now - timedelta(days=91), now)
