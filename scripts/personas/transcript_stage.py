"""persona-record's entry point and the transcript stage (rec-6085; Decisions 199, 263, 293, 298, 303).

record_main runs keyed_run.record exactly as before and keeps its return code, then stages the run's full transcript to the
private staging prefix and writes one transcript-<route>.status line per route. Nothing the stage does can change the
record's outputs or return code. The status line is the only thing that reaches results/; content, keys, hosts and exception
text never do. Standard library plus keyed_run at import; every src import happens inside stage, under its guard.
"""

from __future__ import annotations

import json
import os
import signal
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from scripts.personas import execute, keyed_run

MAX_STDIN = 96 * 1024 * 1024
WALL_SECONDS = 120
LOSS_CLASSES = (
    "content_log_short",
    "content_seq_gap",
    "content_unreadable_line",
    "content_turn_unmapped",
    "assistant_turn_unmapped",
    "system_hash_mismatch",
)
FALLBACK_LINE = "failed error"
Put = Callable[[Mapping[str, str], str, str, str, bytes, str], str]


class _WallExceeded(BaseException):
    pass


def _alarm(signum: int, frame: Any) -> None:
    raise _WallExceeded


def _write_status(results: Path, route: str, line: str) -> None:
    results.mkdir(parents=True, exist_ok=True)
    (results / f"transcript-{route}.status").write_text(line + "\n", encoding="utf-8")


def _content_line(result: dict[str, Any]) -> bool:
    content = result.get("content")
    return result.get("content_status") == "ok" and isinstance(content, str) and bool(content.strip())


def _classify(env: Mapping[str, str], root: Path, route: str, result: dict[str, Any], events: dict[str, Any]) -> Any:
    """("done", status line) when nothing is put, else ("map", sidecar, mapped) for the put path."""
    from src.telemetry import staging
    from src.turn_capture.litellm_producer import CallRefs, call_refs
    from src.turn_capture.litellm_transcripts import Transcripts, map_transcripts

    fail = staging.format_status("failed", "error")
    agent = execute.registry_key(root, route)
    if agent is None:
        return "done", staging.format_status("skipped", "refused")
    sidecar = keyed_run.sidecar_bytes(env, root, agent)
    if sidecar is None:
        return "done", staging.format_status("skipped", "deferred")
    refs = call_refs(events, sidecar)
    if not isinstance(refs, CallRefs):
        return "done", staging.format_status("skipped", type(refs).__name__.lower())
    status = result.get("content_status")
    if not refs.turns and not _content_line(result) and status in ("absent", "ok"):
        return "done", staging.format_status("skipped", "no_events")
    if status != "ok" or not isinstance(result.get("content"), str):
        return "done", fail
    mapped = map_transcripts(events, sidecar, result["content"])
    if not isinstance(mapped, Transcripts):
        return "done", staging.format_status("skipped", type(mapped).__name__.lower())
    if any(mapped.diagnostics.get(name) for name in LOSS_CLASSES):
        return "done", fail
    return "map", sidecar, mapped


def _stage_one(env: Mapping[str, str], work: Path, root: Path, route: str, result: dict[str, Any] | None, put: Put) -> str:
    from src.common import ducklake_runtime
    from src.telemetry import staging
    from src.turn_capture.litellm_producer import PARSER_VERSION, PRODUCER, PRODUCER_VERSION
    from src.turn_capture.render import render_rows_json

    if (work / "prepared" / f"failure-{route}.json").exists():
        return staging.format_status("skipped", "no_events")
    if result is None:
        return staging.format_status("failed", "error")
    events = result.get("events")
    if not isinstance(events, dict):
        return staging.format_status("failed", "error")
    outcome = _classify(env, root, route, result, events)
    if outcome[0] == "done":
        return str(outcome[1])
    _, _, mapped = outcome
    batch = {"table": "telemetry_transcripts", "rows": json.loads(render_rows_json(mapped.rows))}
    doc = {
        "producer": PRODUCER,
        "producer_version": PRODUCER_VERSION,
        "parser_version": PARSER_VERSION,
        "batches": [batch],
        "diagnostics": dict(mapped.diagnostics),
    }
    body = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(body) > staging.BODY_CAP_BYTES:
        return staging.format_status("skipped", "body_cap")
    key = staging.staging_key(
        env.get("GITHUB_RUN_ID", ""), int(env.get("GITHUB_RUN_ATTEMPT", "0")), env.get("GITHUB_JOB", ""), route
    )
    bucket = ducklake_runtime.TELEMETRY_PROD_DATA_PATH.split("//", 1)[-1].split("/", 1)[0]
    policy = json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Action": "s3:PutObject", "Resource": f"arn:aws:s3:::{bucket}/{key}"}],
        },
        separators=(",", ":"),
    )
    token = put(env, env.get("PERSONA_AWS_REGION", ""), bucket, key, body, policy)
    if token == staging.STAGED:
        return staging.STAGED
    return staging.format_status("failed", token if token in staging.FAILED_CLASSES else "error")


def stage(env: Mapping[str, str], work: Path, root: Path, result: dict[str, Any] | None, put: Put | None = None) -> None:
    """Write one transcript-<route>.status for every route record() wrote a results file for; never raises."""
    routes = keyed_run._record_routes(env, work)  # noqa: SLF001 - the one routes reader
    if routes is None:
        return
    results = work / "results"
    put = put or keyed_run.stage_put
    try:
        from src.telemetry import staging

        multi = staging.format_status("skipped", "no_events")
    except BaseException:  # noqa: BLE001 - a broken dependency must not stop the verdict
        for route in routes:
            _safe_write(results, route, FALLBACK_LINE)
        return
    if len(routes) != 1:
        for route in routes:
            _safe_write(results, route, multi)
        return
    route = routes[0]
    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(WALL_SECONDS)
    try:
        line = _stage_one(env, work, root, route, result, put)
    except _WallExceeded:
        line = staging.format_status("failed", "timeout")
    except BaseException:  # noqa: BLE001 - class only, never the message
        line = staging.format_status("failed", "error")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    _safe_write(results, route, line)


def _safe_write(results: Path, route: str, line: str) -> None:
    try:
        _write_status(results, route, line)
    except BaseException:  # noqa: BLE001
        pass


def record_main(argv: Sequence[str] = ()) -> int:
    raw = sys.stdin.buffer.read(MAX_STDIN + 1)
    raw = raw if len(raw) <= MAX_STDIN else b""
    work, root = Path.cwd(), execute.trusted_root()
    code = keyed_run.record(os.environ, work, root, raw)
    if code == 0:
        try:
            stage(os.environ, work, root, keyed_run.launcher_result(raw), keyed_run.stage_put)
        except BaseException:  # noqa: BLE001 - the stage never changes record's code
            pass
    return code
