"""Which reads keep the stored files they fetched in memory for the next read (rec-7494).

A slice, a search and a read of one row fetch the same stored files as the call before them, so DuckDB keeps those files
for the next one. A whole-session, last-rows or seven-day read runs without them and empties them, because it needs the
memory itself.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from src.common.ducklake_content_read_verbs import CONTENT_READER_SETTINGS
from src.telemetry.identity import decode_time_prefix

KEEPING_VERBS = frozenset({"transcript_row_masked", "transcript_slice_masked", "transcript_search_masked"})
KEEP_SETTINGS = ("disable_parquet_prefetching=false", "enable_external_file_cache=true")
KEEP_CAP_BYTES = 300_000_000
# Days stored before rec-7439's smaller files need the whole memory for one read; rec-7611 removes this date with them.
KEEP_FROM = date(2026, 12, 30)
_HELD_SQL = "SELECT coalesce(sum(nr_bytes), 0) FROM duckdb_external_file_cache()"


def keeps(verb: str, session_id: str | None) -> bool:
    """Whether a read of *session_id*'s UTC day by *verb* keeps the files it fetches."""
    return verb in KEEPING_VERBS and session_id is not None and decode_time_prefix(session_id).date() >= KEEP_FROM


def prepare(con: Any, keep: bool) -> None:
    """Set the connection for the next read; a read starts with at most KEEP_CAP_BYTES of kept files, or with none."""
    if not keep or con.execute(_HELD_SQL).fetchall()[0][0] > KEEP_CAP_BYTES:
        for setting in CONTENT_READER_SETTINGS:
            con.execute(f"SET {setting}")
    if keep:
        for setting in KEEP_SETTINGS:
            con.execute(f"SET {setting}")
