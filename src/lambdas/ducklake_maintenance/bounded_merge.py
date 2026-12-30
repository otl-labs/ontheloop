"""The bounded file merge for tables that store whole documents of text (rec-6752).

One merge of a busy UTC day used to unpack that whole day's text into a single file and outgrew the function's memory, which
kills the process before any commit. A table named in BOUNDED_TABLES is merged one output file per call instead, so memory
follows the output file's size, not the day's, and every call commits its own file. Every other table keeps the plain merge.
"""

from __future__ import annotations

import time
from typing import Any

from src.common import ducklake_maintenance as maint

# table -> the size at which DuckLake stops adding files to one output (its per-table target_file_size option).
BOUNDED_TABLES: dict[str, str] = {"telemetry_transcripts": "64MB"}
# A file this large is finished: later passes leave it alone instead of joining it to a second nearly full one.
FINISHED_FILE_BYTES = 40_000_000
# Reading any row fetches its file's whole text column, so a smaller, tighter file is a cheaper one-session read (rec-7439).
# The catalog keeps the option after a code revert: going back means setting "snappy" here, not removing the call.
BOUNDED_COMPRESSION = "zstd"
MERGE_MEMORY_LIMIT = "900MB"
MERGE_TEMP_DIRECTORY = "/tmp/merge-spill"  # noqa: S108 -- the function's only writable path
MERGE_MAX_TEMP_SIZE = "400MB"
# No new output file starts past either bound: the last one has room before the 450 s duration alarm and the 900 s timeout.
MERGE_BUDGET_SECONDS = 300.0
MERGE_MAX_FILES = 40


def _bound_memory(con: Any) -> None:
    """Cache off comes first: a limit below what the external file cache already holds is refused (rec-6555)."""
    con.execute("SET enable_external_file_cache=false")
    con.execute("SET disable_parquet_prefetching=true")
    con.execute(f"SET temp_directory='{MERGE_TEMP_DIRECTORY}'")
    con.execute(f"SET max_temp_directory_size='{MERGE_MAX_TEMP_SIZE}'")
    con.execute(f"SET memory_limit='{MERGE_MEMORY_LIMIT}'")


def merge_table(con: Any, table: str, *, catalog: str, schema: str = "main") -> None:
    """Merge one table's adjacent files; a bounded table stops at its budget and the next pass carries on."""
    target = BOUNDED_TABLES.get(table)
    if target is None:
        maint.merge_adjacent_files(con, [table], catalog=catalog, schema=schema)
        return
    deadline = time.monotonic() + MERGE_BUDGET_SECONDS
    _bound_memory(con)
    for option, value in (("target_file_size", target), ("parquet_compression", BOUNDED_COMPRESSION)):
        con.execute(f"CALL {catalog}.set_option('{option}', '{value}', schema => '{schema}', table_name => '{table}')")
    merge = (
        f"SELECT * FROM ducklake_merge_adjacent_files('{catalog}', '{table}', schema => '{schema}', "
        f"max_compacted_files => 1, max_file_size => {FINISHED_FILE_BYTES})"
    )
    for _ in range(MERGE_MAX_FILES):
        if not con.execute(merge).fetchall():
            return
        if time.monotonic() >= deadline:
            break
    print(f"MERGE_BUDGET_REACHED table={table}: the next pass merges the rest")
