"""MIRROR for write_scd2's check_stored seam (src/common/ducklake_writes.py): a caller's check runs inside the write
transaction, on the row the one existing-row SELECT returned, and its refusal is terminal."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

import pytest

import src.common.ducklake_runtime as rt
from src.common.ducklake_write_rules import existing_row_select, rules_for
from src.common.ducklake_writes import WriteRefusedError
from tests.fixtures.ducklake_fakes import FakeCon, ops_rec_record

pytestmark = pytest.mark.unit

TABLE = "ops_recommendations"
STORED = {"created_timestamp": datetime(2026, 4, 1, tzinfo=timezone.utc), "status": "open", "context_v2_json": "{}"}


def _statements(con: FakeCon) -> list[str]:
    return [sql for sql, _ in con.executed]


def test_a_refusal_rolls_back_before_any_merge_and_is_never_retried() -> None:
    con = FakeCon(created_lookup=[STORED])

    def refuse(stored: Mapping[str, Any]) -> None:
        raise WriteRefusedError("conflict: refused")  # the text an OCC collision carries must not make it retry

    with pytest.raises(WriteRefusedError):
        rt.write_scd2(con, ops_rec_record(status="closed"), table=TABLE, check_stored=refuse)
    statements = _statements(con)
    assert statements.count("BEGIN TRANSACTION") == 1 and statements[-1] == "ROLLBACK"
    assert not any(s.startswith("MERGE INTO") for s in statements)


def test_the_check_reads_the_stored_row_through_the_one_select() -> None:
    con = FakeCon(created_lookup=[STORED])
    seen: list[Mapping[str, Any]] = []
    rt.write_scd2(con, ops_rec_record(), table=TABLE, check_stored=seen.append, stored_columns=("context_v2_json",))
    assert [(row["status"], row["context_v2_json"]) for row in seen] == [("open", "{}")]
    reads = [s for s in _statements(con) if s.startswith("SELECT created_timestamp")]
    assert len(reads) == 1 and "context_v2_json" in reads[0]


def test_an_insert_has_no_stored_row_to_check() -> None:
    con = FakeCon(created_lookup=None)
    seen: list[Mapping[str, Any]] = []
    rt.write_scd2(con, ops_rec_record(), table=TABLE, check_stored=seen.append)
    assert seen == [] and any(s.startswith("MERGE INTO") for s in _statements(con))


def test_extra_columns_join_the_select_once_and_in_order() -> None:
    spec = rt.resolve_table_spec(TABLE)
    rules = rules_for(spec)
    plain = existing_row_select(spec, rules, True)[1]
    widened = existing_row_select(spec, rules, True, ("context_v2_json", "status", "acceptance", "created_timestamp"))[1]
    assert widened[:2] == ("created_timestamp", "status") and list(widened[2:]) == sorted(widened[2:])
    assert set(widened) - set(plain) == {"context_v2_json"} and len(set(widened)) == len(widened)
