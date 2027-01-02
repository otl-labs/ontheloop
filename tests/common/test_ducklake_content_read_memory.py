"""Masked content reads of a busy day fit the content reader's own memory limit (rec-6603, rec-6463).

One UTC day of made-up transcripts in one Parquet row group, the shape the daily merge writes, with half as much text
again as the biggest day stored so far (2026-12-22, 396 MB). A larger day adds only memory for writing the fixture: every read
but the single row already runs out at the structured reader's 300 MB. Module-level importorskip: the fast tier has no duckdb.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast-tier venv")

from fsspec.implementations.local import LocalFileSystem  # noqa: E402

from scripts.telemetry_content import PAGE_ROWS  # noqa: E402
from src.common import ducklake_content_read_verbs as cv  # noqa: E402
from src.common import ducklake_event_reads as ev  # noqa: E402
from src.common import ducklake_runtime as rt  # noqa: E402
from src.lambdas.ducklake_telemetry_content_reader import kept_files  # noqa: E402
from src.telemetry.identity import _assemble_ulid  # noqa: E402
from tests.fixtures import duckdb_connect  # noqa: E402
from tests.fixtures import telemetry_read_db as db  # noqa: E402

_ROWS = 60_000  # below DuckDB's default row group of 122,880 rows, so the day is one row group
_TEXT_BYTES = 10_240
_SESSIONS = 200
_BIG = 25  # every 25th row is the root session's, about 25 MB of text: three times the biggest session seen
_ROOT_ROWS = _ROWS // _BIG
_START_MS = 1_798_000_200_000  # 2026-12-23T04:30:00Z
_ROOT = _assemble_ulid(_START_MS, (0).to_bytes(10, "big"))


def _write_day(path: Path) -> None:
    con = duckdb_connect.connect()
    con.execute("SET TimeZone='UTC'")
    ids = [(i, _assemble_ulid(_START_MS, i.to_bytes(10, "big"))) for i in range(_SESSIONS)]
    con.execute("CREATE TABLE ids (i BIGINT, sid VARCHAR)")
    con.executemany("INSERT INTO ids VALUES (?, ?)", ids)
    start = f"make_timestamptz({_START_MS}000)"
    values = {
        "producer": "'claude_code'",
        "parser_version": "1",
        "tenant_id": "'01ARZ3NDEKTSV4RRFFQ69G5FAV'",
        "project_id": "'01BRZ3NDEKTSV4RRFFQ69G5FBW'",
        "event_id": "lpad(CAST(n AS VARCHAR), 26, '0')",
        "session_id": "sid",
        "session_started_at": f"{start} + to_seconds(CAST(i AS BIGINT))",
        "event_timestamp": f"{start} + to_seconds(n)",
        "created_timestamp": start,
        "source_ordinal": "n",
        "observation_id": f"'o' || CAST(n // {_BIG * 4} AS VARCHAR)",
        "purpose": "['thinking', 'response', 'tool_input', 'tool_result'][1 + (n // 25) % 4]",
        "origin": "'agent'",
        "content": f"repeat(md5(CAST(n AS VARCHAR)), {_TEXT_BYTES // 32})",
        "content_sha256": "md5(CAST(n AS VARCHAR)) || md5(CAST(n AS VARCHAR))",
        "content_bytes": str(_TEXT_BYTES),
    }
    columns = ", ".join(
        f"CAST({values.get(name, 'NULL')} AS {sql_type}) AS {name}"
        for name, sql_type in db.table_columns("telemetry_transcripts").items()
    )
    con.execute(
        f"COPY (SELECT {columns} FROM range({_ROWS}) t(n) JOIN ids ON ids.i = "
        f"CASE WHEN n % {_BIG} = 0 THEN 0 ELSE 1 + n % {_SESSIONS - 1} END) TO '{path}' (FORMAT PARQUET)"
    )
    groups = con.execute(f"SELECT count(DISTINCT row_group_id) FROM parquet_metadata('{path}')").fetchone()
    con.close()
    assert groups == (1,)


@pytest.fixture(scope="module")
def busy_day(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("content_memory") / "day.parquet"
    _write_day(path)
    return path


def _reader(day: Path | str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: Any = None) -> Any:
    """A connection opened by the content reader's own opener settings over *day*, read through *files* when given."""

    def open_connection(**_: Any) -> Any:
        con = duckdb_connect.connect()
        if files is not None:
            con.register_filesystem(files)
        con.execute("SET threads=1")
        con.execute("SET TimeZone='UTC'")
        con.execute(f"ATTACH ':memory:' AS {rt.TELEMETRY_CATALOG_ALIAS}")
        alias = rt.TELEMETRY_CATALOG_ALIAS
        con.execute(f"CREATE VIEW {alias}.telemetry_transcripts AS SELECT * FROM read_parquet('{day}')")
        for table in db.TABLES:
            if table != "telemetry_transcripts":
                columns = ", ".join(f"{name} {sql_type}" for name, sql_type in db.table_columns(table).items())
                con.execute(f"CREATE TABLE {alias}.{table} ({columns})")
        return con

    monkeypatch.setattr(rt, "open_connection", open_connection)
    monkeypatch.setattr(rt, "fetch_dsn", lambda *a, **k: {})
    monkeypatch.setattr(ev, "TELEMETRY_TEMP_DIRECTORY", str(tmp_path / "spill"))
    return ev._telemetry_opener("m", "p", "/e", memory_limit=cv.CONTENT_MEMORY_LIMIT, settings=cv.CONTENT_READER_SETTINGS)()


@pytest.fixture
def reader_con(busy_day: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    con = _reader(busy_day, tmp_path, monkeypatch)
    yield con
    con.close()


def _read(con: Any, verb: str, **params: Any) -> list[dict[str, Any]]:
    return ev.execute_entry(con, cv.CONTENT_READS[verb], {"session_id": _ROOT, **params})


def test_a_session_tree_read_of_a_busy_day_fits(reader_con: Any) -> None:
    for offset in (0, PAGE_ROWS):
        rows = _read(reader_con, "session_transcript_masked", offset=offset, max_rows=PAGE_ROWS)
        assert len(rows) == PAGE_ROWS and rows[0]["total_rows"] == _ROOT_ROWS
        assert all(len(r["content"]) == _TEXT_BYTES for r in rows)


def test_a_slice_read_of_a_busy_day_fits(reader_con: Any) -> None:
    for _ in range(2):
        rows = _read(reader_con, "transcript_slice_masked", last_steps=2, purposes=list(cv.DEFAULT_PURPOSES))
        assert rows and all(len(r["content"]) == _TEXT_BYTES for r in rows)


def test_a_search_read_of_a_busy_day_fits(reader_con: Any) -> None:
    for _ in range(2):
        rows = _read(reader_con, "transcript_search_masked", purposes=list(cv.DEFAULT_PURPOSES), from_row=0, pattern="abc")
        assert len(rows) == _ROOT_ROWS and all(len(r["content"]) == _TEXT_BYTES for r in rows)


def test_a_single_row_read_of_a_busy_day_fits(reader_con: Any) -> None:
    row = {"producer": "claude_code", "event_id": "0" * 26, "parser_version": 1, "offset": 0, "max_bytes": 1000}
    for _ in range(2):
        rows = _read(reader_con, "transcript_row_masked", **row)
        assert len(rows) == 1 and len(rows[0]["content"]) == _TEXT_BYTES


_LARGE_ROWS, _LARGE_BYTES, _LARGE_EVERY = 9_000, 45_000, 30  # one row group, about 390 MB of file


def _write_large_rows(path: Path) -> None:
    """Rows of base64 of hash bytes, which barely compress; every 30th row is the root session's."""
    con = duckdb_connect.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute("SET threads=1")
    con.execute(
        "CREATE TABLE pool AS SELECT p, (SELECT string_agg(to_base64(unhex(md5((p * 100000 + j)::VARCHAR))), '') "
        "FROM range(2700) x(j)) AS t FROM range(300) q(p)"
    )
    ids = [(i, _assemble_ulid(_START_MS, i.to_bytes(10, "big"))) for i in range(_SESSIONS)]
    con.execute("CREATE TABLE ids (i BIGINT, sid VARCHAR)")
    con.executemany("INSERT INTO ids VALUES (?, ?)", ids)
    start = f"make_timestamptz({_START_MS}000)"
    values = {
        "producer": "'claude_code'",
        "parser_version": "1",
        "tenant_id": "'01ARZ3NDEKTSV4RRFFQ69G5FAV'",
        "project_id": "'01BRZ3NDEKTSV4RRFFQ69G5FBW'",
        "event_id": "lpad(CAST(n AS VARCHAR), 26, '0')",
        "session_id": "sid",
        "session_started_at": f"{start} + to_seconds(CAST(i AS BIGINT))",
        "event_timestamp": f"{start} + to_seconds(n)",
        "created_timestamp": start,
        "source_ordinal": "n",
        "observation_id": f"'o' || CAST(n // {_LARGE_EVERY * 4} AS VARCHAR)",
        "purpose": f"['thinking', 'response', 'tool_input', 'tool_result'][1 + (n // {_LARGE_EVERY}) % 4]",
        "origin": "'agent'",
        "content": "body",
        "content_sha256": "md5(CAST(n AS VARCHAR)) || md5(CAST(n AS VARCHAR))",
        "content_bytes": "strlen(body)",
    }
    columns = ", ".join(
        f"CAST({values.get(name, 'NULL')} AS {sql_type}) AS {name}"
        for name, sql_type in db.table_columns("telemetry_transcripts").items()
    )
    con.execute(
        f"COPY (SELECT {columns} FROM (SELECT n, "
        f"CASE WHEN n % {_LARGE_EVERY} = 0 THEN 0 ELSE 1 + n % {_SESSIONS - 1} END AS i, "
        f"md5(CAST(n AS VARCHAR)) || (SELECT substr(t, 1 + CAST(n % 997 AS INTEGER), {_LARGE_BYTES}) FROM pool "
        f"WHERE p = n % 300) AS body FROM range({_LARGE_ROWS}) t(n)) JOIN ids USING (i) ORDER BY n) "
        f"TO '{path}' (FORMAT PARQUET)"
    )
    groups = con.execute(f"SELECT count(DISTINCT row_group_id) FROM parquet_metadata('{path}')").fetchone()
    con.close()
    assert groups == (1,)


def test_reads_of_a_day_of_large_rows_fit_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day = tmp_path / "large.parquet"
    _write_large_rows(day)
    reads = (
        ("transcript_slice_masked", {"last_steps": 1, "purposes": list(cv.DEFAULT_PURPOSES)}),
        ("transcript_search_masked", {"purposes": list(cv.DEFAULT_PURPOSES), "from_row": 0, "pattern": "abc"}),
        ("session_transcript_masked", {"offset": 0, "max_rows": PAGE_ROWS}),
    )
    for verb, params in reads:
        con = _reader(day, tmp_path, monkeypatch)
        try:
            assert _read(con, verb, **params), verb
        finally:
            con.close()


class _CountedFiles(LocalFileSystem):
    """Local files under counted://, which DuckDB treats as remote ones, counting the bytes it asks for."""

    protocol = "counted"
    cachable = False

    def __init__(self) -> None:
        super().__init__()
        self.fetched = 0

    @classmethod
    def _strip_protocol(cls, path: Any, remove_trailing_slash: bool = False) -> str:
        return str(path).removeprefix("counted://")

    def _open(self, path: str, mode: str = "rb", **_: Any) -> Any:
        handle = open(path, mode)
        read = handle.read

        def counted(size: int = -1) -> bytes:
            data = read(size)
            self.fetched += len(data)
            return data

        return SimpleNamespace(read=counted, seek=handle.seek, tell=handle.tell, close=handle.close, closed=False, mode=mode)


def test_a_repeat_read_of_a_day_downloads_no_file_again(
    busy_day: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.utime(busy_day, (_START_MS / 1000, _START_MS / 1000))  # DuckDB keeps nothing of a file changed in the last seconds
    files = _CountedFiles()
    con = _reader(f"counted://{busy_day}", tmp_path, monkeypatch, files)

    def fetched(verb: str, keep: bool, **params: Any) -> int:
        kept_files.prepare(con, keep)
        before = files.fetched
        assert _read(con, verb, **params)
        return files.fetched - before

    search = {"purposes": list(cv.DEFAULT_PURPOSES), "from_row": 0, "pattern": "abc"}
    slice_ = {"purposes": list(cv.DEFAULT_PURPOSES), "last_steps": 1}
    tree = {"offset": 0, "max_rows": PAGE_ROWS}
    text = 1_000_000
    try:
        assert fetched("transcript_slice_masked", True, **slice_) > text
        assert fetched("transcript_slice_masked", True, **slice_) == 0
        assert fetched("transcript_search_masked", True, **search) == 0
        assert fetched("session_transcript_masked", False, **tree) > text
        assert fetched("transcript_slice_masked", True, **slice_) > text
        monkeypatch.setattr(kept_files, "KEEP_CAP_BYTES", 0)
        assert fetched("transcript_slice_masked", True, **slice_) > text
    finally:
        con.close()
