"""Which reads keep the stored files they fetched, and what the connection is told before each read (rec-7494)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest

from src.common.ducklake_content_read_verbs import CONTENT_READS
from src.lambdas.ducklake_telemetry_content_reader import kept_files
from src.telemetry.identity import _assemble_ulid

pytestmark = pytest.mark.unit

_OFF = ["SET enable_external_file_cache=false", "SET disable_parquet_prefetching=true"]
_ON = ["SET disable_parquet_prefetching=false", "SET enable_external_file_cache=true"]


def _session(day: date) -> str:
    at = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return _assemble_ulid(int(at.timestamp() * 1000), (7).to_bytes(10, "big"))


class Con:
    def __init__(self, held: int) -> None:
        self.held = held
        self.sets: list[str] = []

    def execute(self, sql: str) -> Con:
        if sql.startswith("SET "):
            self.sets.append(sql)
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [(self.held,)]


def test_only_the_named_verbs_keep_files() -> None:
    session = _session(kept_files.KEEP_FROM)
    assert {verb for verb in CONTENT_READS if not kept_files.keeps(verb, session)} == {
        "session_transcript_masked",
        "transcript_last_rows_masked",
        "transcript_window_search_masked",
    }


def test_days_stored_in_large_files_keep_nothing() -> None:
    before = _session(kept_files.KEEP_FROM - timedelta(days=1))
    assert not kept_files.keeps("transcript_slice_masked", before)
    assert not kept_files.keeps("transcript_slice_masked", None)


@pytest.mark.parametrize(
    "keep, held, expected",
    [
        (False, 0, _OFF),
        (True, kept_files.KEEP_CAP_BYTES, _ON),
        (True, kept_files.KEEP_CAP_BYTES + 1, _OFF + _ON),
    ],
)
def test_files_are_emptied_past_the_cap_and_before_a_read_that_keeps_none(keep: bool, held: int, expected: list[str]) -> None:
    con = Con(held)
    kept_files.prepare(con, keep)
    assert con.sets == expected
