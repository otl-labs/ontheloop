"""The staged-transcript ingest core, pure over one object's bytes (rec-6084; Decision 304 cl.1-3).

prepare_staged turns the rows-doc a public-runner job staged into the append requests the telemetry writer sends through
append_request. Every refusal is 422 staged_invalid with a fixed reason token, refuses the whole object and precedes any write
(Decision 210 cl.1). The checks run in a fixed order: envelope and producer, payload identity, the write-time mask,
classification (inline, spill, over_cap), chunking and the request grammar, append's own prepare_batch over every row
(after the same attach_blob_uris append_request applies), then the run binding. Responses and errors carry counts and
tokens only.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.common.ducklake_telemetry_blobs import attach_blob_uris, content_uri_for
from src.common.ducklake_telemetry_txn import TelemetryRequestError
from src.row_rules.rules import RowRuleError, check_content_integrity
from src.sensitive_values import PROFILES, mask
from src.telemetry.append import EventTableSpec, prepare_batch
from src.telemetry.blobs import MAX_BLOB_ITEMS
from src.telemetry.gate import GateError, GrainConflictError, RowRuleGateError
from src.telemetry.request import AppendRequest, RequestError, TableShape, parse_append_request
from src.telemetry.staging import LITELLM_PRODUCER, session_ref_pattern

TABLE = "telemetry_transcripts"
MAX_CHUNK_ROWS = 2000
MAX_CHUNK_INLINE_BYTES = 4 * 1024 * 1024
OVERSIZE = "oversize"
_ENVELOPE_KEYS = frozenset({"producer", "producer_version", "parser_version", "batches", "diagnostics"})
_DIAGNOSTIC_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_PLACEHOLDER_REF = "staged"


@dataclass(frozen=True)
class SpillPayload:
    content_uri: str
    data: bytes
    sha256: str


@dataclass(frozen=True)
class StagedPlan:
    chunks: list[AppendRequest]
    spills: list[SpillPayload]
    object_rows: int
    collapsed: int
    spilled: int
    omitted_oversize: int
    diagnostics: dict[str, int] = field(default_factory=dict)


def _refuse(reason: str, **fields: Any) -> TelemetryRequestError:
    return TelemetryRequestError(422, "staged_invalid", {"reason": reason, **fields}, "staged object invalid")


def _envelope(body: bytes) -> tuple[list[dict[str, Any]], dict[str, int]]:
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError):
        raise _refuse("envelope") from None
    if not isinstance(doc, dict) or set(doc) != _ENVELOPE_KEYS:
        raise _refuse("envelope")
    if doc["producer"] != LITELLM_PRODUCER:
        raise _refuse("producer")
    batches = doc["batches"]
    if not isinstance(batches, list) or len(batches) != 1:
        raise _refuse("envelope")
    batch = batches[0]
    if not isinstance(batch, dict) or set(batch) != {"table", "rows"} or batch["table"] != TABLE:
        raise _refuse("envelope")
    rows = batch["rows"]
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise _refuse("envelope")
    if any(row.get("producer") != LITELLM_PRODUCER for row in rows):
        raise _refuse("producer")
    diagnostics = doc["diagnostics"]
    counts = (
        {k: v for k, v in diagnostics.items() if _DIAGNOSTIC_KEY.match(str(k)) and type(v) is int}
        if isinstance(diagnostics, dict)
        else {}
    )
    return rows, counts


def _check_identity(rows: list[dict[str, Any]], spec: EventTableSpec) -> None:
    rule = spec.rules.content
    assert rule is not None
    for index, row in enumerate(rows):
        payload = row.get(rule.inline)
        if payload is None:
            continue
        if not isinstance(payload, str):
            raise _refuse("payload_identity", row=index)
        try:
            check_content_integrity(TABLE, row, spec.rules)
        except RowRuleError as exc:
            raise _refuse("payload_identity", row=index, rule=exc.rule, column=exc.column) from None
        except UnicodeEncodeError:
            raise _refuse("payload_identity", row=index) from None


def _check_mask(rows: list[dict[str, Any]], inline: str, profile: str) -> None:
    if profile not in PROFILES:
        raise TelemetryRequestError(500, "projection_defect", {}, "the projected mask profile is unknown")
    classes: dict[str, int] = {}
    for row in rows:
        payload = row.get(inline)
        if payload is None:
            continue
        for name, count in mask(payload, profile).counts.items():
            classes[name] = classes.get(name, 0) + count
    if classes:
        raise _refuse("mask_tripwire", classes=classes)


def _classify(rows: list[dict[str, Any]], spec: EventTableSpec) -> tuple[list[dict[str, Any]], list[bool], dict[int, bytes]]:
    rule = spec.rules.content
    assert rule is not None and rule.cap is not None
    out: list[dict[str, Any]] = []
    is_spill: list[bool] = []
    payloads: dict[int, bytes] = {}
    for index, row in enumerate(rows):
        fresh = dict(row)
        payload = fresh.get(rule.inline)
        spill = False
        if payload is not None and fresh.get("content_omitted_reason") is None:
            size = len(payload.encode("utf-8"))
            if size > rule.threshold:
                data = payload.encode("utf-8")
                del fresh[rule.inline]
                if size > rule.cap:
                    fresh["content_omitted_reason"] = OVERSIZE
                else:
                    spill = True
                    payloads[index] = data
        out.append(fresh)
        is_spill.append(spill)
    return out, is_spill, payloads


def _chunks(rows: list[dict[str, Any]], is_spill: list[bool], inline: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = inline_bytes = spills = 0
    for index, row in enumerate(rows):
        add = len(row[inline].encode("utf-8")) if row.get(inline) is not None else 0
        over = (
            index - start >= MAX_CHUNK_ROWS
            or inline_bytes + add > MAX_CHUNK_INLINE_BYTES
            or spills + (1 if is_spill[index] else 0) > MAX_BLOB_ITEMS
        )
        if over:
            spans.append((start, index))
            start, inline_bytes, spills = index, 0, 0
        inline_bytes += add
        spills += 1 if is_spill[index] else 0
    spans.append((start, len(rows)))
    return spans


def _bind_run(rows: list[dict[str, Any]], run_id: str, run_attempt: int, job: str) -> None:
    pattern = session_ref_pattern(run_id, run_attempt, job)
    for index, row in enumerate(rows):
        ref = row.get("session_ref")
        if not isinstance(ref, str) or pattern.fullmatch(ref) is None:
            raise _refuse("run_binding", row=index)


def prepare_staged(
    body: bytes,
    *,
    run_id: str,
    run_attempt: int,
    job: str,
    spec: EventTableSpec,
    mask_profile: str,
    tenant_id: str,
    project_id: str,
    now: datetime,
) -> StagedPlan:
    rule = spec.rules.content
    if rule is None or rule.cap is None:
        raise TelemetryRequestError(500, "projection_defect", {}, "the bundled projection declares no payload rule")
    rows, diagnostics = _envelope(body)
    _check_identity(rows, spec)
    _check_mask(rows, rule.inline, mask_profile)
    classified, is_spill, payloads = _classify(rows, spec)
    shapes = {TABLE: TableShape.from_spec(spec)}
    chunks: list[AppendRequest] = []
    parsed_rows: list[dict[str, Any]] = []
    for start, end in _chunks(classified, is_spill, rule.inline):
        try:
            parsed = parse_append_request(
                {"project_ref": _PLACEHOLDER_REF, "batches": [{"table": TABLE, "rows": classified[start:end]}]}, shapes
            )
        except RequestError as exc:
            raise _refuse(
                "request_grammar", row=None if exc.row is None else exc.row + start, column=exc.column, cause=exc.reason
            ) from None
        chunks.append(parsed)
        parsed_rows.extend(parsed.batches[0][1])
    try:
        attached = attach_blob_uris(
            parsed_rows, tenant_id=tenant_id, project_id=project_id, threshold=rule.threshold, cap=rule.cap
        )
        prepared = prepare_batch(spec, attached, tenant_id=tenant_id, project_id=project_id, now=now)
    except RowRuleGateError as exc:
        raise _refuse("row_rule", table=exc.table, row=exc.row, rule=exc.rule, column=exc.column) from None
    except GateError as exc:
        raise _refuse("row_rule", table=exc.table, row=exc.row, rule=str(exc.reason), column=exc.column) from None
    except GrainConflictError:
        raise _refuse("grain_conflict") from None
    except TelemetryRequestError:
        raise _refuse("row_rule", column="session_ref") from None
    _bind_run(parsed_rows, run_id, run_attempt, job)
    spills: dict[str, SpillPayload] = {}
    for index, data in payloads.items():
        row = attached[index]
        uri = content_uri_for(tenant_id, project_id, row["session_ref"], row["session_started_at"], row["content_sha256"])
        spills.setdefault(uri, SpillPayload(uri, data, row["content_sha256"]))
    omitted = sum(1 for row in classified if row.get("content_omitted_reason") == OVERSIZE)
    return StagedPlan(
        chunks=chunks,
        spills=list(spills.values()),
        object_rows=len(rows),
        collapsed=prepared.collapsed,
        spilled=sum(is_spill),
        omitted_oversize=omitted,
        diagnostics=diagnostics,
    )


__all__ = ["MAX_CHUNK_INLINE_BYTES", "MAX_CHUNK_ROWS", "SpillPayload", "StagedPlan", "TABLE", "prepare_staged"]
