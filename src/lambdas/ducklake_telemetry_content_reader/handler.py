"""ducklake_telemetry_content_reader Lambda entrypoint (Decision 239).

Serves production transcript text masked, through closed verbs only (one row, one session tree, one slice of a session,
search of a session or of up to seven days),
on the telemetry reader's SELECT-only catalog login attached READ_ONLY. Env-pinned to the production telemetry catalog.
Every served byte is masked here, every named_read writes exactly one value-free access-log line, and reads cover the last
90 days. Actions: describe and named_read. A stub package until rec-4696 builds, locks and deploys it.
"""

from __future__ import annotations

import json
import os
import time
from datetime import timedelta
from typing import Any, Callable

from src.common import ducklake_event_reads as ev
from src.common import ducklake_handler_errors as handler_errors
from src.common import ducklake_read_deadline as deadline
from src.common import ducklake_runtime as rt
from src.common.ducklake_content_read_verbs import (
    CONTENT_MEMORY_LIMIT,
    CONTENT_READER_SETTINGS,
    CONTENT_READS,
    content_read_version,
    day_in_read_window,
    in_read_window,
    search_values,
    tree_in_read_window,
    utc_now,
    window_search_values,
)
from src.common.ducklake_metrics import log_invocation
from src.lambdas.ducklake_telemetry_content_reader import access_log, masked, search, window_search
from src.lambdas.ducklake_telemetry_content_reader import slice as slicing

FUNCTION = "telemetry_content_reader"
EXTENSION_DIRECTORY = os.environ.get("DUCKLAKE_EXTENSION_DIRECTORY", rt.LAMBDA_EXTENSION_DIRECTORY)
SERVED_VERBS = frozenset(CONTENT_READS)
SESSION_VERB = "session_transcript_masked"
SLICE_VERB = "transcript_slice_masked"
SEARCH_VERB = "transcript_search_masked"
WINDOW_VERB = window_search.VERB
MAX_RESPONSE_BYTES = 6_000_000
_REFUSED_KEYS = ("deadline_ms", "window", "window_days", "limit")


def _dsn_parameter() -> str:
    parameter = os.environ.get("TELEMETRY_DSN_PARAMETER", "")
    if not parameter:
        raise rt.DuckLakeRuntimeError(
            "TELEMETRY_DSN_PARAMETER is not set: the content reader needs the telemetry reader login"
        )
    return parameter


def _describe() -> dict[str, Any]:
    meta_schema, data_path = ev.telemetry_pin()
    verbs: dict[str, Any] = {}
    for name, entry in CONTENT_READS.items():
        params_schema = ev._described_params(entry)
        if name == SESSION_VERB:
            params_schema["properties"]["include_tool_output"] = {"type": "boolean"}
        if name in (SEARCH_VERB, WINDOW_VERB):
            params_schema["properties"]["case_insensitive"] = {"type": "boolean"}
        if name == WINDOW_VERB:
            params_schema["properties"]["producers"] = {"type": "array", "items": {"type": "string"}}
        verbs[name] = {
            "table": entry.tables[0],
            "description": entry.description,
            "params": list(entry.params) + (["include_tool_output"] if name == SESSION_VERB else []),
            "params_schema": params_schema,
            "read_version": content_read_version(entry),
            "kind": ev.KIND,
            "tables": list(entry.tables),
            "catalog": ev.CATALOG,
            "binding": entry.binding,
        }
    return {
        "ok": True,
        "function": FUNCTION,
        "catalog": {
            "meta_schema": meta_schema,
            "data_path_is_smoke": data_path.rstrip("/") == rt.SMOKE_DATA_PATH.rstrip("/"),
        },
        "verbs": verbs,
    }


def _response(status: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(payload)}


def _parse_event(event: Any) -> Any:
    if isinstance(event, dict) and event.get("body") is not None:
        body = event["body"]
        if isinstance(body, str):
            return json.loads(body) if body else {}
        if isinstance(body, dict):
            return body
    return event if isinstance(event, dict) else {}


def _guard_response_size(response: dict[str, Any], payload: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    size = len(json.dumps(response).encode("utf-8"))
    meta["response_bytes"] = size
    if size <= MAX_RESPONSE_BYTES:
        return response
    return _response(
        413,
        {
            "ok": False,
            "error_type": "response_too_large",
            "action": "named_read",
            "bytes": size,
            "cap": MAX_RESPONSE_BYTES,
            "hint": "use a smaller max_rows or max_bytes",
        },
    )


def _tool_output_flag(entry_verb: str, params: Any) -> tuple[Any, bool]:
    if entry_verb != SESSION_VERB or not isinstance(params, dict) or "include_tool_output" not in params:
        return params, False
    rest = dict(params)
    flag = rest.pop("include_tool_output")
    if not isinstance(flag, bool):
        raise ev.EventReadInputError(entry_verb, "include_tool_output", "must be a boolean")
    return rest, flag


def _outside_window(verb: str) -> dict[str, Any]:
    return _response(404, {"ok": False, "error_type": "outside_read_window", "verb": verb})


def _reads(meta: dict[str, Any], remaining_ms: Callable[[], float] | None) -> Callable[[Callable[[Any], Any]], Any]:
    """A run(query) over the warm READ_ONLY connection, under the deadline, reopened once for a dead connection."""
    meta_schema, data_path = ev.telemetry_pin()
    acquire = ev.telemetry_acquirer(
        meta_schema,
        data_path,
        EXTENSION_DIRECTORY,
        dsn_parameter=_dsn_parameter(),
        read_only=True,
        memory_limit=CONTENT_MEMORY_LIMIT,
        settings=CONTENT_READER_SETTINGS,
    )
    under_deadline = deadline.runner(remaining_ms, None, lambda: ev._INTERRUPTED_SLOTS.add(ev.TELEMETRY_SLOT))

    def run(query: Callable[[Any], Any]) -> Any:
        con, conn_meta = acquire()
        meta.update(connect_ms=conn_meta["connect_ms"], connect_reused=conn_meta["reused"])
        try:
            return under_deadline(con, lambda: query(con))
        except Exception as exc:  # noqa: BLE001 -- narrowed immediately to the dead-connection case
            if not rt.is_dead_connection_error(exc):
                raise
            con, conn_meta = acquire(force_reopen=True)
            meta.update(connect_ms=conn_meta["connect_ms"], connect_reused=conn_meta["reused"], reopened=True)
            return under_deadline(con, lambda: query(con))

    return run


def _window_read(
    entry: Any, params: Any, meta: dict[str, Any], remaining_ms: Callable[[], float] | None
) -> tuple[list[dict[str, Any]], masked.Served] | dict[str, Any]:
    """The window search: its params and 90-day limit are checked before any connection; then one statement per day."""
    started = time.perf_counter()
    values = window_search_values(ev.bind_values(entry, params), params, utc_now())
    ev.require_production_pin()
    if not day_in_read_window(values["part_from"], utc_now()):
        return _outside_window(entry.verb)
    meta["days"] = (values["part_from"].date().isoformat(), (values["part_to"] - timedelta(days=1)).date().isoformat())
    run = _reads(meta, remaining_ms)
    return window_search.serve_window_search(
        lambda day: run(lambda con: window_search.run_day(con, day, values)), values, lambda: time.perf_counter() - started
    )


def _session_read(
    entry: Any, params: Any, meta: dict[str, Any], remaining_ms: Callable[[], float] | None
) -> tuple[list[dict[str, Any]], masked.Served] | dict[str, Any]:
    """The four verbs bound by a session id, decided from its time prefix before any connection."""
    verb = entry.verb
    params, include_tool_output = _tool_output_flag(verb, params)
    values = ev.bind_values(entry, params)
    meta["session_id"] = values["session_id"]
    if verb == SEARCH_VERB:
        values = search_values(values, params)
        params = {**params, "purposes": values["purposes"], "from_row": values["from_row"]}
    ev.require_production_pin()
    if not in_read_window(values["session_id"], utc_now()):
        return _outside_window(verb)
    run = _reads(meta, remaining_ms)
    rows = run(lambda con: ev.execute_entry(con, entry, params))
    if verb == SESSION_VERB:
        started = rows[0].get("tree_started_at") if rows else None
        if started is not None and not tree_in_read_window(started, utc_now()):
            return _outside_window(verb)
        return masked.serve_session(rows, values, include_tool_output, remaining_ms)
    if verb == SLICE_VERB:
        return slicing.serve_slice(rows, values, remaining_ms)
    if verb == SEARCH_VERB:
        return search.serve_search(rows, values, remaining_ms)
    return masked.serve_row(rows, values)


def _named_read(payload: dict[str, Any], meta: dict[str, Any], remaining_ms: Callable[[], float] | None) -> dict[str, Any]:
    if not meta.get("caller_present"):
        return _response(403, {"ok": False, "error_type": "missing_caller_identity", "action": "named_read"})
    verb = payload.get("verb")
    if not isinstance(verb, str) or verb not in SERVED_VERBS:
        return _response(400, {"ok": False, "error_type": "unknown_verb", "served": sorted(SERVED_VERBS)})
    meta["verb"] = verb
    if any(key in payload for key in _REFUSED_KEYS):
        return _response(400, {"ok": False, "error_type": "bad_request", "error": "unsupported request field"})
    entry = CONTENT_READS[verb]
    try:
        read = _window_read if verb == WINDOW_VERB else _session_read
        result = read(entry, payload.get("params") or {}, meta, remaining_ms)
        if isinstance(result, dict):
            return result
        served_rows, served = result
    except ev.EventReadInputError as exc:
        handler_errors.log_named_read_input(exc, function=FUNCTION, verb=exc.verb, request_id=meta.get("request_id"))
        return _response(
            400,
            {
                "ok": False,
                "error_type": "named_read_input",
                "verb": exc.verb,
                "error_class": exc.error_class,
                "error": handler_errors.redact(str(exc)),
            },
        )
    except rt.VersionMismatchError:
        return _response(500, {"ok": False, "error_type": "version_mismatch"})
    except window_search.GateDefectError:
        return _response(500, {"ok": False, "error_type": "gate_defect"})
    except rt.DuckLakeRuntimeError:
        return _response(500, {"ok": False, "error_type": "runtime"})
    meta["served"] = served
    return _response(
        200,
        {
            "ok": True,
            "verb": verb,
            "registry_version": rt.NAMED_READS_VERSION,
            "read_version": content_read_version(entry),
            "rows": served_rows,
            "row_count": len(served_rows),
        },
    )


def _action_describe(_payload: dict[str, Any], _meta: dict[str, Any], _remaining_ms: Any) -> dict[str, Any]:
    return _response(200, _describe())


_ACTIONS: dict[str, Callable[[dict[str, Any], dict[str, Any], Callable[[], float] | None], dict[str, Any]]] = {
    "describe": _action_describe,
    "named_read": _named_read,
}


def _handle(payload: dict[str, Any], meta: dict[str, Any], remaining_ms: Callable[[], float] | None) -> dict[str, Any]:
    action = payload.get("action")
    fn = _ACTIONS.get(action) if isinstance(action, str) else None
    if fn is None:
        return _response(400, {"ok": False, "error": "unknown action", "actions": sorted(_ACTIONS)})
    return fn(payload, meta, remaining_ms)


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """Entrypoint: dispatch, then one invocation line and, for a named_read, exactly one access-log line on every path."""
    started = time.perf_counter()
    payload: dict[str, Any] = {}
    meta: dict[str, Any] = {
        "connect_ms": None,
        "connect_reused": None,
        "reopened": False,
        "response_bytes": None,
        "request_id": handler_errors.request_id(context),
        "verb": "unknown",
        "session_id": None,
        "days": (None, None),
        "served": masked.Served(0, 0, {}),
        "caller_present": access_log.caller_fields(event) is not None,
    }
    status = 500
    try:
        try:
            parsed = _parse_event(event)
        except (ValueError, RecursionError):
            parsed = None
        if not isinstance(parsed, dict):
            status, body = handler_errors.bad_request(FUNCTION, "unknown")
            return _response(status, body)
        payload = parsed
        response = _guard_response_size(
            _handle(payload, meta, getattr(context, "get_remaining_time_in_millis", None)), payload, meta
        )
        status = response["statusCode"]
        return response
    except Exception as exc:
        ev.drop_connection_after_out_of_memory(exc)
        action = payload.get("action")
        status, body = handler_errors.terminal(
            exc,
            function=FUNCTION,
            action=action if isinstance(action, str) and action in _ACTIONS else "unknown",
            request_id=meta["request_id"],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            reopened=bool(meta["reopened"]),
        )
        return _response(status, body)
    finally:
        action = payload.get("action")
        if action == "named_read":
            served = meta["served"] if status == 200 else masked.Served(0, 0, {})
            access_log.write(
                event,
                meta["verb"],
                status,
                served.rows,
                served.masked_bytes,
                served.mask_counts,
                meta["request_id"],
                meta["session_id"],
                *meta["days"],
            )
        log_invocation(
            FUNCTION,
            action if isinstance(action, str) and action in _ACTIONS else "unknown",
            status,
            meta["connect_ms"],
            meta["connect_reused"],
            meta["reopened"],
            (time.perf_counter() - started) * 1000.0,
            response_bytes=meta["response_bytes"],
        )
