"""Integration-marked real-DuckLake conformance for the destructive GC primitives and the gc_ops
read-path check, on the pinned engine.

Every other GC test drives these functions through connection doubles, which cannot see two
engine-level defects that split the 2026-09-20 production gc_ops pass (18,744 files deleted from S3
and still listed as scheduled for deletion; the post-pass read check failing on every run):

- expire_snapshots / cleanup_old_files must run their DuckLake statement to completion, or the
  catalog change is discarded while cleanup's storage deletes stand;
- verify_read_path's time-travel SQL must parse (the alias goes before AT, not after it).

A third is invisible on local files: the engine caches the bytes of REMOTE Parquet files, which ran the function out of
memory (rec-6555), so that test serves the data files over loopback HTTP.
"""

from __future__ import annotations

import functools
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import pytest

from src.common import ducklake_gc_verification as gcver
from src.common import ducklake_maintenance as maint

pytestmark = pytest.mark.integration

_CATALOG = "lake"


@functools.lru_cache(maxsize=1)
def _has_ducklake_extension() -> bool:
    """Return True if the ducklake extension is available over the network."""
    try:
        import duckdb

        c = duckdb.connect()
        c.execute("INSTALL ducklake; LOAD ducklake")
        c.close()
        return True
    except Exception:  # noqa: BLE001
        return False


def _attach(tmp_path: Path):
    import duckdb

    c = duckdb.connect()
    c.execute("LOAD ducklake")
    c.execute("SET ducklake_default_data_inlining_row_limit=0")
    c.execute("SET TimeZone='UTC'")
    c.execute(f"ATTACH 'ducklake:{tmp_path / 'cat.db'}' AS {_CATALOG} (DATA_PATH '{tmp_path / 'data'}/')")
    return c


@pytest.fixture
def con(tmp_path: Path):
    """A catalog holding compaction leftovers (scheduled for deletion) and several snapshots."""
    if not _has_ducklake_extension():
        pytest.skip("ducklake extension unavailable (no network)")
    c = _attach(tmp_path)
    c.execute(f"CREATE TABLE {_CATALOG}.t (id INTEGER, v VARCHAR)")
    for i in range(6):
        c.execute(f"INSERT INTO {_CATALOG}.t VALUES ({i}, 'v{i}')")
    c.execute(f"UPDATE {_CATALOG}.t SET v = v || '_u' WHERE id < 3")
    c.execute(f"SELECT * FROM ducklake_merge_adjacent_files('{_CATALOG}')").fetchall()
    yield c
    c.close()


def _scheduled(c) -> int:
    return c.execute(f"SELECT count(*) FROM __ducklake_metadata_{_CATALOG}.ducklake_files_scheduled_for_deletion").fetchone()[
        0
    ]


def _snapshots(c) -> int:
    return c.execute(f"SELECT count(*) FROM ducklake_snapshots('{_CATALOG}')").fetchone()[0]


def _files_on_disk(tmp_path: Path) -> int:
    return sum(1 for p in (tmp_path / "data").rglob("*") if p.is_file())


def test_cleanup_old_files_records_its_deletes_in_the_catalog(con, tmp_path):
    scheduled_before = _scheduled(con)
    files_before = _files_on_disk(tmp_path)
    assert scheduled_before > 0, "fixture must leave compaction leftovers scheduled for deletion"

    # _now a week ahead, so every scheduled file is past the 7-day grace floor.
    deleted = maint.cleanup_old_files(con, catalog=_CATALOG, _now=datetime.now(timezone.utc) + timedelta(days=8))

    assert deleted == scheduled_before
    assert _files_on_disk(tmp_path) == files_before - deleted
    assert _scheduled(con) == 0, "storage deletes happened but the catalog still lists them as scheduled"
    con.close()
    reopened = _attach(tmp_path)
    try:
        assert _scheduled(reopened) == 0
        assert reopened.execute(f"SELECT count(*) FROM {_CATALOG}.t").fetchone()[0] == 6
    finally:
        reopened.close()


def test_expire_snapshots_commits_what_it_reports(con, tmp_path):
    # expire_snapshots' cutoff literal has second granularity: the fixture's snapshots share one
    # second, so put the retained (floor=1) snapshot in a later second than the ones to expire.
    time.sleep(1.1)
    con.execute(f"INSERT INTO {_CATALOG}.t VALUES (6, 'v6')")
    before = _snapshots(con)

    expired = maint.expire_snapshots(
        con, catalog=_CATALOG, retain_days=0, floor=1, _now=datetime.now(timezone.utc) + timedelta(days=1)
    )

    assert expired > 0
    assert _snapshots(con) == before - expired
    con.close()
    reopened = _attach(tmp_path)
    try:
        assert _snapshots(reopened) == before - expired
    finally:
        reopened.close()


def test_verify_read_path_scans_at_the_snapshot_on_the_pinned_engine(con):
    snapshot_id = con.execute(
        f"SELECT snapshot_id FROM ducklake_snapshots('{_CATALOG}') ORDER BY snapshot_time DESC LIMIT 1"
    ).fetchone()[0]

    result = gcver.verify_read_path(con, snapshot_id, ["t"], catalog=_CATALOG)

    assert result["t"]["row_count"] == 6
    assert result["t"]["value_aggregate"] is not None


@pytest.fixture
def http_root(tmp_path: Path):
    """Serve tmp_path with HTTP range requests, as S3 does; yields the base URL."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:
            pass

        def _serve(self, *, body: bool) -> None:
            path = tmp_path / unquote(self.path).lstrip("/")
            if not path.is_file():
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            data = path.read_bytes()
            wanted = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            start = int(wanted[1]) if wanted else 0
            end = min(int(wanted[2]) if wanted and wanted[2] else len(data) - 1, len(data) - 1)
            self.send_response(206 if wanted else 200)
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Last-Modified", "Mon, 21 Dec 2026 00:00:00 GMT")
            if wanted:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.end_headers()
            if body:
                self.wfile.write(data[start : end + 1])

        def do_GET(self) -> None:
            self._serve(body=True)

        def do_HEAD(self) -> None:
            self._serve(body=False)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def _file_cache_bytes(c) -> int:
    return c.execute("SELECT memory_usage_bytes FROM duckdb_memory() WHERE tag = 'EXTERNAL_FILE_CACHE'").fetchone()[0]


def test_the_bounded_read_check_keeps_no_remote_file_bytes(tmp_path, http_root, monkeypatch):
    if not _has_ducklake_extension():
        pytest.skip("env: ducklake extension unavailable (no network)")
    import duckdb

    monkeypatch.setattr(gcver, "READ_CHECK_TEMP_DIRECTORY", str(tmp_path / "spill"))
    writer = _attach(tmp_path)
    writer.execute(f"CREATE TABLE {_CATALOG}.t AS SELECT i AS id, sha256(i::VARCHAR) AS body FROM range(100000) r(i)")
    snapshot_id = writer.execute(f"SELECT max(snapshot_id) FROM ducklake_snapshots('{_CATALOG}')").fetchone()[0]
    writer.close()

    def scan(*, bounded: bool) -> tuple[dict, int]:
        c = duckdb.connect()
        c.execute("INSTALL httpfs; LOAD httpfs; LOAD ducklake; SET threads=1; SET TimeZone='UTC'")
        c.execute(
            f"ATTACH 'ducklake:{tmp_path / 'cat.db'}' AS {_CATALOG} "
            f"(DATA_PATH '{http_root}/data/', OVERRIDE_DATA_PATH true, READ_ONLY)"
        )
        if bounded:
            gcver.bound_read_check_memory(c)
        result = gcver.verify_read_path(c, snapshot_id, ["t"], catalog=_CATALOG)
        cached = _file_cache_bytes(c)
        c.close()
        return result, cached

    unbounded_result, unbounded_cached = scan(bounded=False)
    bounded_result, bounded_cached = scan(bounded=True)

    assert unbounded_result["t"]["row_count"] == 100000
    assert bounded_result == unbounded_result
    assert unbounded_cached > 1_000_000, "the control scan must fill the cache, or this test proves nothing"
    assert bounded_cached == 0
