"""The writer's half of the closing gate: a write that ends a work item is checked against the row the writer itself read.

write_scd2 calls the check inside its transaction, on the row its one existing-row SELECT returned (Decision 210 cl.2,
Decision 88), so a caller that skips the portal and a row that changed after the portal read it both meet the same rule. The
rule is src/row_rules/closure_record.py; the argv prefixes a monitor closes come from field_semantics.yaml.

Exempt: a test- row may move with no record. The deploy gates and the portal's selftest write such rows straight to this
writer, and no closing record fits a row that never was work. A record supplied for a test- row is still checked, which is
how the per-deploy gate proves this check is live.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from src.common.ducklake_scd2_schema import STATUS_TRANSITIONS, load_field_semantics
from src.common.ducklake_writes import WriteRefusedError
from src.row_rules.closure_record import STORED_COLUMNS, closure_refusal, control_segments

PROBE_ID_PREFIX = "test-"


class ClosureRecordError(WriteRefusedError):
    """A write into a resolved status whose closing record is absent or does not hold for the stored row."""

    def __init__(self, message: str, awaiting_proof: bool) -> None:
        self.awaiting_proof = awaiting_proof
        super().__init__(message)


def _prefixes(table: str, source: str) -> list[list[str]]:
    listed: Mapping[str, list[str]] = load_field_semantics()["ops_tables"][table]["monitor_closed_probes"]
    return [segments[0] for probe in listed.get(source, []) if (segments := control_segments(probe))]


def write_scd2_guard(table: str, record: Mapping[str, Any], event: Mapping[str, Any]) -> dict[str, Any]:
    """The write_scd2 keyword arguments that bind the closing rule, or none when this write cannot end a work item.

    It binds when the table declares resolved statuses and the write ends in one or carries a closing record."""
    resolved = STATUS_TRANSITIONS.get(table, {}).get("resolved", frozenset())
    supplied = event.get("closure_record")
    status = record.get("status")  # a non-string is the schema gate's to refuse, not a TypeError here
    if not resolved or (not (isinstance(status, str) and status in resolved) and supplied is None):
        return {}
    key = str(record.get("id"))

    def check(stored: Mapping[str, Any]) -> None:
        if supplied is None and key.startswith(PROBE_ID_PREFIX):
            return
        refusal = closure_refusal(
            stored,
            record,
            key,
            event.get("closing_sha"),
            supplied,
            resolved=resolved,
            prefixes_for=lambda source: _prefixes(table, source),
            now=datetime.now(timezone.utc),
        )
        if refusal is not None:
            raise ClosureRecordError(f"{key}: {refusal.reason}", refusal.awaiting_proof)

    check_stored: Callable[[Mapping[str, Any]], None] = check
    return {"check_stored": check_stored, "stored_columns": STORED_COLUMNS}
