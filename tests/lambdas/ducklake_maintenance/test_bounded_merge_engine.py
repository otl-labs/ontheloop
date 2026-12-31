"""Integration-marked real-engine proof of the bounded merge (rec-6752): a busy day ends in several files near the target size
where the plain merge makes one, no row is lost, a finished file is left alone, and the maintenance login may set the
option on a Neon-shaped catalog. A missing extension or database fails, never skips (rec-4071)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.common import ducklake_maintenance as maint
from src.common import ducklake_runtime as rt
from src.lambdas.ducklake_maintenance import bounded_merge as bm
from tests.fixtures import ducklake_pg_stage as pg_stage
from tests.fixtures import telemetry_read_db as db

pytestmark = pytest.mark.integration

_TABLE = "telemetry_transcripts"
_TARGET = 2_000_000
_FINISHED = 1_500_000


@pytest.fixture
def small_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(bm.BOUNDED_TABLES, _TABLE, "2MB")
    monkeypatch.setattr(bm, "FINISHED_FILE_BYTES", _FINISHED)


def _add_files(con: Any, start: int, files: int, rows: int = 50) -> None:
    """Each insert commits one file of about 100 KB of text that does not compress below half."""
    values = {
        **{k: f"'{v}'" for k, v in db.base_row().items() if isinstance(v, str)},
        "parser_version": "1",
        "event_id": "left(upper(md5(i::VARCHAR)), 26)",
        "session_started_at": "TIMESTAMPTZ '2026-12-22 00:00:00+00'",
        "content": "(SELECT string_agg(md5((i * 1000 + x)::VARCHAR), '') FROM range(125) r(x))",
    }
    select = ", ".join(f"CAST({values.get(c, 'NULL')} AS {t}) AS {c}" for c, t in db.table_columns(_TABLE).items())
    for n in range(start, start + files):
        con.execute(
            f"INSERT INTO {db.ALIAS}.{_TABLE} SELECT {select} FROM (SELECT unnest(range({n * rows}, {(n + 1) * rows})) AS i)"
        )


def _files(con: Any) -> dict[str, int]:
    sql = f"SELECT data_file, data_file_size_bytes FROM ducklake_list_files('{db.ALIAS}', '{_TABLE}')"
    return dict(con.execute(sql).fetchall())


def _digest(con: Any) -> tuple[Any, ...]:
    return con.execute(f"SELECT count(*), bit_xor(hash(event_id, content)) FROM {db.ALIAS}.{_TABLE}").fetchone()


def test_a_busy_day_ends_in_bounded_files_with_every_row_kept(tmp_path: Path, small_bounds: None) -> None:
    con = db.open_local_lake(tmp_path)
    _add_files(con, 0, 60)
    before = _digest(con)
    bm.merge_table(con, _TABLE, catalog=db.ALIAS)
    sizes = list(_files(con).values())
    assert 2 <= len(sizes) <= 6
    assert max(sizes) < _TARGET + _FINISHED
    assert _digest(con) == before


def test_the_plain_merge_puts_the_same_day_in_one_file(tmp_path: Path) -> None:
    con = db.open_local_lake(tmp_path)
    _add_files(con, 0, 60)
    maint.merge_adjacent_files(con, [_TABLE], catalog=db.ALIAS)
    assert len(_files(con)) == 1


def test_later_passes_leave_a_finished_file_alone(tmp_path: Path, small_bounds: None) -> None:
    con = db.open_local_lake(tmp_path)
    _add_files(con, 0, 60)
    bm.merge_table(con, _TABLE, catalog=db.ALIAS)
    finished = {f for f, size in _files(con).items() if size >= _FINISHED}
    _add_files(con, 60, 5)
    bm.merge_table(con, _TABLE, catalog=db.ALIAS)
    assert finished and finished <= set(_files(con))


def test_merged_files_are_zstd_and_an_idle_pass_rewrites_nothing(tmp_path: Path, small_bounds: None) -> None:
    con = db.open_local_lake(tmp_path)
    _add_files(con, 0, 60)
    before = _digest(con)
    bm.merge_table(con, _TABLE, catalog=db.ALIAS)
    merged = _files(con)
    for file in merged:
        assert con.execute(f"SELECT DISTINCT compression FROM parquet_metadata('{file}')").fetchall() == [("ZSTD",)]
    bm.merge_table(con, _TABLE, catalog=db.ALIAS)
    assert _files(con) == merged
    assert _digest(con) == before


def test_the_maintenance_login_may_set_the_option_on_the_telemetry_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _allow_network_for_integration: None
) -> None:
    stage = pg_stage.build_stage(tmp_path, monkeypatch, read_all=False)
    try:
        con = stage.shared_owner(pg_stage.TELEMETRY)
        con.execute(f"CREATE TABLE {rt.CATALOG_ALIAS}.{_TABLE} (a INT)")
        for value in (1, 2, 3):
            con.execute(f"INSERT INTO {rt.CATALOG_ALIAS}.{_TABLE} VALUES (?)", [value])
        snapshots = f"SELECT count(*) FROM ducklake_snapshots('{rt.CATALOG_ALIAS}')"
        taken = con.execute(snapshots).fetchone()[0]
        for _ in range(2):
            bm.merge_table(con, _TABLE, catalog=rt.CATALOG_ALIAS)
        assert con.execute(snapshots).fetchone()[0] == taken + 1
        rows = stage.sql(
            f"SELECT key, value, scope FROM {pg_stage.TELEMETRY}.ducklake_metadata WHERE scope = 'table' ORDER BY key"
        )
        assert rows == [("parquet_compression", "zstd", "table"), ("target_file_size", "64000000", "table")]
        assert con.execute(f"SELECT list(a ORDER BY a) FROM {rt.CATALOG_ALIAS}.{_TABLE}").fetchone()[0] == [1, 2, 3]
    finally:
        stage.close()
