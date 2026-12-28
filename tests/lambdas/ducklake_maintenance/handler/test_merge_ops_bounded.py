"""merge_ops wiring for the bounded merge (rec-6752): transcripts go through it, every other table keeps the plain merge, and
an out-of-memory error in it is recorded for that table while the rest of the pass still runs."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

import src.lambdas.ducklake_maintenance.handler as h
from src.common.ducklake_runtime import DuckLakeRuntimeError
from tests.fixtures.ducklake_maintenance_handler import _FULL_DSN

pytestmark = pytest.mark.unit

EVENT = {"action": "merge_ops", "data_path": "s3://b/t/", "meta_schema": "ducklake_telemetry"}
TABLES = ["telemetry_sessions", "telemetry_transcripts"]
CLEAN: dict[str, Any] = {"failures": [], "refused": [], "per_table": [], "skipped": [], "deferred": []}


class FakeCon:
    def __init__(self, *, fail_transcripts: bool) -> None:
        self.fail = fail_transcripts
        self.merges: list[str] = []
        self.rows: list[tuple[str]] = []

    def execute(self, sql: str, *_: Any) -> FakeCon:
        self.rows = [(name,) for name in TABLES] if "information_schema" in sql else []
        if "ducklake_merge_adjacent_files" in sql:
            self.merges.append(sql)
            if self.fail and "telemetry_transcripts" in sql:
                raise RuntimeError("Out of Memory Error")
        return self

    def fetchall(self) -> list[tuple[str]]:
        return self.rows

    def close(self) -> None: ...


def _run(con: FakeCon) -> tuple[dict[str, Any] | None, Exception | None, dict[str, float]]:
    emitted: dict[str, float] = {}
    with (
        patch.object(h.rt, "fetch_dsn", return_value=_FULL_DSN),
        patch.object(h.rt, "open_connection", return_value=con),
        patch.object(h.maint, "_count_files", return_value=1),
        patch.object(h.current_compaction, "compact_current_tables", return_value={**CLEAN}),
        patch.object(h, "_catalog_sink", return_value=lambda name, value: emitted.__setitem__(name, value)),
    ):
        try:
            return h.action_merge_ops(EVENT, None), None, emitted
        except DuckLakeRuntimeError as exc:
            return None, exc, emitted


def test_only_transcripts_take_the_bounded_merge() -> None:
    con = FakeCon(fail_transcripts=False)
    result, error, emitted = _run(con)
    assert error is None and result is not None and result["ok"] is True
    assert ["max_compacted_files => 1" in sql for sql in con.merges] == [False, True]
    assert emitted["MergeOpsPassFailed"] == 0.0


def test_a_transcripts_failure_is_recorded_and_the_other_table_still_merges() -> None:
    con = FakeCon(fail_transcripts=True)
    _, error, emitted = _run(con)
    assert "telemetry_transcripts" in str(error) and "Out of Memory" in str(error)
    assert any("telemetry_sessions" in sql for sql in con.merges)
    assert emitted["MergeOpsTableFailure"] == 1.0 and emitted["MergeOpsPassFailed"] == 1.0
