"""compare_catalog: which live-versus-declared differences open the alarm, and which are only printed (rec-8195)."""

from __future__ import annotations

from typing import Any

import pytest

from src.common.ducklake_column_drift import OPS, TELEMETRY, ColumnDrift, compare_catalog
from src.common.ducklake_scd2_schema import load_field_semantics
from tests.fixtures.live_columns import matching

pytestmark = pytest.mark.unit
SEM = load_field_semantics()
RECS = "ops_recommendations_current"


def _ops(live: dict[str, Any], pending: dict[str, Any] | None = None) -> ColumnDrift:
    return compare_catalog(OPS, live, SEM, pending or {})


@pytest.mark.parametrize("catalog", [OPS, TELEMETRY])
def test_matching_catalog_has_no_finding_and_no_note(catalog: str) -> None:
    assert compare_catalog(catalog, matching(catalog), SEM, {}) == ColumnDrift((), ())


def test_each_catalog_expects_its_own_tables() -> None:
    ops, telemetry = set(matching(OPS)), set(matching(TELEMETRY))
    assert {RECS, "ops_recommendations_history", "ops_decisions_current", "ops_entity_counters"} <= ops
    assert {"telemetry_sessions", "telemetry_transcripts", "ops_tenants_current", "ops_entity_counters"} <= telemetry
    assert ops & telemetry == {"ops_entity_counters"}


def test_missing_extra_type_and_tightened_columns_are_findings() -> None:
    live = matching(OPS)
    del live[RECS]["title"]
    live[RECS]["stray"] = {"type": "VARCHAR", "nullable": True}
    live[RECS]["created_timestamp"]["type"] = "VARCHAR"
    live[RECS]["context"]["nullable"] = False
    assert _ops(live).findings == (
        f"ops.{RECS}: column context is declared nullable, live NOT NULL",
        f"ops.{RECS}: column created_timestamp is declared TIMESTAMP WITH TIME ZONE, live VARCHAR",
        f"ops.{RECS}: column stray is live, not declared",
        f"ops.{RECS}: column title is declared, not live",
    )


def test_absent_expected_table_is_a_finding_and_an_absent_dormant_or_smoke_one_is_silent() -> None:
    live = matching(OPS)
    assert "ops_priority_queue_current" not in live and "ops_smoke_events_history" not in live
    del live["ops_decisions_history"]
    assert _ops(live) == ColumnDrift(("ops.ops_decisions_history: declared table is absent",), ())


def test_a_dormant_table_that_is_live_is_still_compared() -> None:
    live = matching(OPS) | {"ops_priority_queue_current": {"rec_id": {"type": "BIGINT", "nullable": False}}}
    assert any(f.startswith("ops.ops_priority_queue_current: column rec_id is declared VARCHAR") for f in _ops(live).findings)


def test_pending_columns_are_notes_on_their_own_side_only() -> None:
    live = matching(OPS)
    del live[RECS]["title"], live["ops_recommendations_history"]["title"]
    drift = _ops(live, {"ops_recommendations": {"history": [], "current": ["title"]}})
    assert drift.findings == ("ops.ops_recommendations_history: column title is declared, not live",)
    assert drift.notes == (f"ops.{RECS}: column title is declared, not live (pending_reconcile)",)


def test_a_looser_live_null_rule_and_an_unregistered_table_are_notes() -> None:
    live = matching(OPS) | {"scratch": {"a": {"type": "VARCHAR", "nullable": True}}}
    live[RECS]["title"]["nullable"] = True
    assert _ops(live) == ColumnDrift(
        (), (f"ops.{RECS}: declared NOT NULL, live nullable: title", "ops.scratch: live table no contract registers")
    )


def test_another_warehouse_with_its_own_tables_compares_the_same_way() -> None:
    column = {"sql_type": "BIGINT", "nullable": True}
    semantics = {"ops_tables": {"orders": {"status": "live", "history_table": "orders_h", "current_table": "orders_c"}}}
    semantics["ops_tables"]["orders"]["columns"] = {"n": column}
    live = {"orders_h": {"n": {"type": "BIGINT", "nullable": True}}, "orders_c": {"n": {"type": "DOUBLE", "nullable": True}}}
    assert compare_catalog(OPS, live, semantics, {}).findings == ("ops.orders_c: column n is declared BIGINT, live DOUBLE",)


def test_unknown_catalog_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown catalog"):
        compare_catalog("other", {}, SEM, {})


def test_a_column_that_arrived_and_is_still_listed_as_pending_is_a_note() -> None:
    drift = _ops(matching(OPS), {"ops_recommendations": {"current": ["title"]}})
    assert drift == ColumnDrift((), (f"ops.{RECS}: column title is live and still listed in pending_reconcile",))
