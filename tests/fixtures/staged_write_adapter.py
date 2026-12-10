"""Adapter for the write-time conformance test: one scenario record through the staged-ingest core (Decision 210)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from src.common.ducklake_telemetry_ingest import prepare_staged
from src.common.ducklake_telemetry_txn import TelemetryRequestError
from src.common.ducklake_write_rules import RowRuleViolationError
from src.telemetry.staging import LITELLM_PRODUCER
from tests.fixtures.turn_capture_ducklake import load_specs

RUN_ID, ATTEMPT, JOB = "123456789", 1, "run"
TENANT = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
PROJECT = "01BX5ZZKBKACTAV9WEVGEMMVRY"
NOW = datetime(2026, 1, 1, 12, 0, 30, 999_999, tzinfo=timezone.utc)
_DERIVED_REFUSAL = "writer_derived"


def _json(value: Any) -> Any:
    return (
        value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        if isinstance(value, datetime)
        else value
    )


def staged_row(record: dict[str, Any]) -> dict[str, Any]:
    row = {k: _json(v) for k, v in record.items() if v is not None}
    if record.get("producer") == "claude_code":
        row["producer"] = LITELLM_PRODUCER
    if "session_ref" in record:
        row["session_ref"] = f"{LITELLM_PRODUCER}:gha:{RUN_ID}/{ATTEMPT}/{JOB}/1"
    return row


def ingest_staged(table: str, record: dict[str, Any]) -> None:
    row = staged_row(record)
    body = json.dumps(
        {
            "producer": LITELLM_PRODUCER,
            "producer_version": "t",
            "parser_version": 3,
            "batches": [{"table": table, "rows": [row]}],
            "diagnostics": {},
        }
    ).encode()
    try:
        prepare_staged(
            body,
            run_id=RUN_ID,
            run_attempt=ATTEMPT,
            job=JOB,
            spec=load_specs()[table],
            mask_profile="write_time",
            tenant_id=TENANT,
            project_id=PROJECT,
            now=NOW,
        )
    except TelemetryRequestError as exc:
        f = exc.fields
        reason = f.get("reason")
        if reason == "row_rule" and f.get("rule"):
            raise RowRuleViolationError(table, f["rule"], f["column"]) from None
        if reason == "producer":
            kind = "not_null" if record.get("producer") is None else "accepted_values"
            raise RowRuleViolationError(table, kind, "producer") from None
        if reason == "payload_identity":
            sha_pattern = load_specs()[table].rules.patterns.get("content_sha256")
            sha = record.get("content_sha256")
            if sha is not None and sha_pattern is not None and sha_pattern.fullmatch(str(sha)) is None:
                raise RowRuleViolationError(table, "pattern", "content_sha256") from None
            missing = next((c for c in ("content_bytes", "content_sha256") if record.get(c) is None), None)
            if missing is not None:
                raise RowRuleViolationError(table, "not_null", missing) from None
            raise RowRuleViolationError(table, f.get("rule", "integrity"), f.get("column", "content")) from None
        if reason == "request_grammar" and f.get("cause") == _DERIVED_REFUSAL:
            raise RowRuleViolationError(table, _DERIVED_REFUSAL, f["column"]) from None
        raise
