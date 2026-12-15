"""The ingest_staged_transcripts verb body (rec-6084; Decision 304): one staged persona transcript becomes transcript rows.

The writer builds the staging key from the run fields (no listing, no caller-supplied key), reads that one object through the
StagedStore, lets the pure core refuse the whole object before any write, puts the spills it derived itself, then appends each
chunk through append_request. Responses and the C6 line carry counts and fixed tokens only; run_id is a digit string.
"""

from __future__ import annotations

import os
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from src.common import ducklake_telemetry_blobs as blobs
from src.common.ducklake_telemetry_append import append_request
from src.common.ducklake_telemetry_ingest import prepare_staged
from src.common.ducklake_telemetry_staged_store import StagedStore, make_staging_store
from src.common.ducklake_telemetry_txn import TelemetryRequestError, invalid_string_field
from src.lambdas.ducklake_telemetry_writer import telemetry_edge as edge
from src.telemetry.staging import BODY_CAP_BYTES, staging_key

ACTION = "ingest_staged_transcripts"
ALLOWED_KEYS = frozenset({"action", "component", "project_ref", "run_id", "run_attempt", "job", "route"})
SAFETY_MARGIN_MS = 20_000
_STORE: dict[str, StagedStore] = {}


def _staged_store() -> StagedStore:
    if "store" not in _STORE:
        data_path, region = os.environ.get("TELEMETRY_DATA_PATH", ""), os.environ.get("AWS_REGION", "")
        if not data_path or not region:
            raise TelemetryRequestError(500, "telemetry_env_unset", {}, "required environment variable is not set")
        _STORE["store"] = make_staging_store(data_path, region)
    return _STORE["store"]


def _bad(field: str) -> TelemetryRequestError:
    return TelemetryRequestError(400, "bad_request", {"field": field})


def _fields(body: dict[str, Any]) -> tuple[str, int, str, str, str]:
    if not set(body) <= ALLOWED_KEYS:
        raise TelemetryRequestError(400, "bad_request", {"allowed_keys": sorted(ALLOWED_KEYS - {"action"})})
    bad = invalid_string_field({k: body[k] for k in ("component", "project_ref", "run_id", "job", "route") if k in body})
    if bad is not None:
        raise _bad(bad)
    for name in ("project_ref", "run_id", "run_attempt", "job", "route"):
        if name not in body:
            raise _bad(name)
    if not isinstance(body["project_ref"], str) or not body["project_ref"]:
        raise _bad("project_ref")
    try:
        staging_key(body["run_id"], body["run_attempt"], body["job"], body["route"])
    except ValueError as exc:
        raise _bad(str(exc)) from None
    return body["run_id"], body["run_attempt"], body["job"], body["route"], body["project_ref"]


def _mask_profile(semantics: dict[str, Any]) -> str:
    entry = semantics["ops_tables"][blobs.TRANSCRIPTS].get("staged_path_rules") or {}
    profile = (entry.get(ACTION) or {}).get("mask_profile")
    if not isinstance(profile, str):
        raise TelemetryRequestError(500, "projection_defect", {}, "the bundled projection declares no staged mask rule")
    return profile


def ingest_staged_transcripts(request: Any, con: Any, deps: Any) -> dict[str, Any]:
    run_id, run_attempt, job, route, project_ref = _fields(request.body)
    stats = deps.stats
    ingest: dict[str, Any] = {"run_id": run_id, "run_attempt": run_attempt, "job": job, "route": route}
    if stats is not None:
        stats.ingest = ingest
    if deps.data_path_is_smoke:
        raise TelemetryRequestError(403, "staging_disabled", {})
    specs, _ = edge._specs_and_shapes(deps.semantics)
    tenant_id = edge._tenant_id(con, request, deps.semantics)
    if stats is not None:
        stats.tenant_id = tenant_id
    data = _staged_store().read_staged(staging_key(run_id, run_attempt, job, route), BODY_CAP_BYTES)
    project_id = blobs.known_project_id(con, tenant_id, project_ref, deps.semantics)
    if project_id is None:
        raise TelemetryRequestError(409, "project_unregistered", {"remedy": "register_project", "retryable": True})
    if stats is not None:
        stats.project_id = project_id
    plan = prepare_staged(
        data,
        run_id=run_id,
        run_attempt=run_attempt,
        job=job,
        spec=specs[blobs.TRANSCRIPTS],
        mask_profile=_mask_profile(deps.semantics),
        tenant_id=tenant_id,
        project_id=project_id,
        now=datetime.now(timezone.utc),
    )
    ingest.update(object_rows=plan.object_rows, spilled=plan.spilled, omitted_oversize=plan.omitted_oversize)
    for spill in plan.spills:
        deps.blob_store.put_blob(spill.content_uri, spill.data, spill.sha256)
    component = request.body.get("component", "unknown")
    submitted = collapsed = inserted = 0
    complete = True
    for position, chunk in enumerate(plan.chunks):
        if position and _out_of_time(stats):
            complete = False
            break
        outcome = append_request(
            con,
            replace(chunk, project_ref=project_ref, component=component),
            tenant_id=tenant_id,
            specs=specs,
            semantics=deps.semantics,
            metric_sink=deps.metric_sink,
            sleep=deps.sleep,
            store=deps.blob_store,
        )
        result = outcome.tables[blobs.TRANSCRIPTS]
        submitted += result.submitted
        collapsed += result.collapsed
        inserted += result.inserted
        ingest.update(collapsed=collapsed)
        if stats is not None:
            stats.tables = {blobs.TRANSCRIPTS: (submitted, inserted)}
    ingest["complete"] = complete
    if stats is not None:
        stats.tables = {blobs.TRANSCRIPTS: (submitted, inserted)}
    return {
        "ok": True,
        "complete": complete,
        "object_bytes": len(data),
        "tables": {blobs.TRANSCRIPTS: {"submitted": submitted, "collapsed": collapsed, "inserted": inserted}},
        "spilled": plan.spilled,
        "omitted_oversize": plan.omitted_oversize,
        "diagnostics": plan.diagnostics,
    }


def _out_of_time(stats: Any) -> bool:
    deadline = getattr(stats, "deadline_ms", None)
    return deadline is not None and deadline - time.time() * 1000 < SAFETY_MARGIN_MS


__all__ = ["ACTION", "ALLOWED_KEYS", "SAFETY_MARGIN_MS", "ingest_staged_transcripts"]
