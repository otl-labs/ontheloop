"""MIRROR for src/lambdas/ducklake_maintenance/bounded_merge.py (rec-6752): transcripts are merged one bounded file per
call with the cache off and a memory limit, stops at its time budget, and every other table keeps the plain merge."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from src.common import ducklake_maintenance_scope as scope
from src.common.ducklake_scd2_schema import load_field_semantics
from src.lambdas.ducklake_maintenance import bounded_merge as bm

pytestmark = pytest.mark.unit

TABLE = "telemetry_transcripts"


class FakeCon:
    """Records each statement; the merge call returns one row per output file until `files` runs out."""

    def __init__(self, files: int = 0, *, raises_on: str | None = None) -> None:
        self.files = files
        self.raises_on = raises_on
        self.sql: list[str] = []

    def execute(self, sql: str) -> FakeCon:
        self.sql.append(sql)
        if self.raises_on and self.raises_on in sql:
            raise RuntimeError("Out of Memory Error")
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        if self.files <= 0:
            return []
        self.files -= 1
        return [("main", TABLE, 2, 1)]

    @property
    def merges(self) -> list[str]:
        return [s for s in self.sql if "ducklake_merge_adjacent_files" in s]


def test_a_bounded_table_is_merged_one_file_per_call_until_nothing_is_left() -> None:
    con = FakeCon(files=3)
    bm.merge_table(con, TABLE, catalog="ops_catalog")
    assert len(con.merges) == 4
    assert all("max_compacted_files => 1" in s and "max_file_size => 40000000" in s for s in con.merges)


def test_memory_is_bounded_and_the_target_set_before_the_first_merge() -> None:
    con = FakeCon()
    bm.merge_table(con, TABLE, catalog="ops_catalog")
    first_merge = con.sql.index(con.merges[0])
    before = con.sql[:first_merge]
    assert before[0] == "SET enable_external_file_cache=false"
    assert "SET disable_parquet_prefetching=true" in before
    assert "SET memory_limit='900MB'" in before and "SET temp_directory='/tmp/merge-spill'" in before
    assert (
        "CALL ops_catalog.set_option('target_file_size', '64MB', schema => 'main', table_name => 'telemetry_transcripts')"
        in (before)
    )


def test_a_bounded_table_is_written_as_zstd_from_the_first_merge() -> None:
    con = FakeCon(files=1)
    bm.merge_table(con, TABLE, catalog="ops_catalog")
    before = con.sql[: con.sql.index(con.merges[0])]
    assert (
        "CALL ops_catalog.set_option('parquet_compression', 'zstd', schema => 'main', table_name => 'telemetry_transcripts')"
        in before
    )


def test_a_full_file_counts_as_finished() -> None:
    """A finished size at or above the target would rewrite every full file on every pass."""
    assert all(bm.FINISHED_FILE_BYTES < int(size.removesuffix("MB")) * 1_000_000 for size in bm.BOUNDED_TABLES.values())


def test_the_time_budget_stops_the_loop_and_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = iter([0.0, 200.0, 299.9, 300.0])
    monkeypatch.setattr(bm.time, "monotonic", lambda: next(clock))
    con = FakeCon(files=50)
    bm.merge_table(con, TABLE, catalog="ops_catalog")
    assert len(con.merges) == 3
    assert "MERGE_BUDGET_REACHED table=telemetry_transcripts" in capsys.readouterr().out


def test_one_pass_writes_at_most_the_file_cap(capsys: pytest.CaptureFixture[str]) -> None:
    con = FakeCon(files=1000)
    bm.merge_table(con, TABLE, catalog="ops_catalog")
    assert len(con.merges) == 40
    assert "MERGE_BUDGET_REACHED" in capsys.readouterr().out


def test_a_failed_merge_call_reaches_the_caller() -> None:
    with pytest.raises(RuntimeError, match="Out of Memory"):
        bm.merge_table(FakeCon(raises_on="ducklake_merge_adjacent_files"), TABLE, catalog="ops_catalog")


def test_every_other_table_keeps_the_plain_merge_and_its_settings() -> None:
    con = FakeCon(files=1)
    bm.merge_table(con, "telemetry_observations", catalog="ops_catalog")
    assert con.sql == ["SELECT * FROM ducklake_merge_adjacent_files('ops_catalog', 'telemetry_observations', schema='main')"]


def test_every_bounded_table_is_registered() -> None:
    assert set(bm.BOUNDED_TABLES) <= set(scope.build_registry(load_field_semantics()))


def test_the_deployed_bundle_carries_every_module_of_the_package() -> None:
    package = Path(bm.__file__).parent
    root = package.parents[2]
    includes = set(yaml.safe_load((package / "manifest.yaml").read_text(encoding="utf-8"))["includes"])
    assert {str(path.relative_to(root)) for path in package.glob("*.py")} <= includes | {
        "src/lambdas/ducklake_maintenance/handler.py"
    }
