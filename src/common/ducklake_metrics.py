"""DuckLake CloudWatch metric emission and log lines (EC9; split from ducklake_runtime).

Owner concern: best-effort CloudWatch metric emission for the write path, the invocation line, and the timings of a
new catalog connection's steps. No dependency on ducklake_scd2_schema or any other DuckLake module -- this is a pure
AWS-emission leaf.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable

# CloudWatch metric namespace for OCC-retry + commit-latency emission (EC9).
CLOUDWATCH_NAMESPACE = "DuckLakeWriter"
INVOCATION_NAMESPACE = "DuckLakeInvocation"
HANDLED_FAILURES = "HandledFailures"

_connect_steps: ContextVar[list[dict[str, Any]] | None] = ContextVar("ducklake_connect_steps", default=None)
_process_connects = 0


def emit_metric(
    name: str,
    value: float,
    *,
    namespace: str = CLOUDWATCH_NAMESPACE,
    unit: str = "None",
    profile: str | None = None,
    client: Any = None,
    dimensions: dict[str, str] | None = None,
) -> None:
    """Emit a single CloudWatch metric datum. Best-effort: a metrics failure must not fail a write.

    Pass `client` to inject a CloudWatch client (tests / a shared client). In the Lambda the ambient
    execution-role credentials are used (no profile). `dimensions` makes the datum a distinct
    CloudWatch metric: an alarm declared with no dimensions never sees a dimensioned datum.
    """
    try:
        if client is None:
            import boto3  # noqa: PLC0415

            from scripts.aws_profile import resolve_aws_profile  # noqa: PLC0415

            session = boto3.Session(profile_name=resolve_aws_profile(profile))
            client = session.client("cloudwatch")
        datum: dict[str, Any] = {"MetricName": name, "Value": float(value), "Unit": unit}
        if dimensions:
            datum["Dimensions"] = [{"Name": k, "Value": v} for k, v in dimensions.items()]
        client.put_metric_data(Namespace=namespace, MetricData=[datum])
    except Exception:  # noqa: BLE001 -- metrics are observability, never a write-blocking failure
        pass


def make_metric_sink(
    *, namespace: str = CLOUDWATCH_NAMESPACE, client: Any = None, profile: str | None = None
) -> Callable[[str, float], None]:
    """Build a metric_sink(name, value) closure for write_scd2 that emits to CloudWatch."""

    def _sink(name: str, value: float) -> None:
        unit = "Milliseconds" if name.endswith("Ms") else "Count"
        emit_metric(name, value, namespace=namespace, unit=unit, client=client, profile=profile)

    return _sink


def add_handled_failure(line: dict[str, Any], status: int) -> None:
    """Add the HandledFailures count to a log line that answers 500 or above; any other line is left as it is.

    A handler that answers its own 5xx returns normally, so AWS/Lambda Errors stays zero. CloudWatch extracts the count
    from the line (Embedded Metric Format, Text log format), so the role needs no metrics grant. FunctionName is the
    function's own name, never a caller value, so a smoke twin has its own series.
    """
    if status < 500:
        return
    block = line.setdefault("_aws", {"Timestamp": int(time.time() * 1000), "CloudWatchMetrics": []})
    block["CloudWatchMetrics"].append(
        {
            "Namespace": INVOCATION_NAMESPACE,
            "Dimensions": [["FunctionName"]],
            "Metrics": [{"Name": HANDLED_FAILURES, "Unit": "Count"}],
        }
    )
    line["FunctionName"] = os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or "unknown"
    line[HANDLED_FAILURES] = 1


def log_invocation(
    function: str,
    action: str,
    status: int,
    connect_ms: float | None,
    connect_reused: bool | None,
    reopened: bool,
    elapsed_ms: float,
    *,
    response_bytes: int | None = None,
) -> None:
    """Print one compact JSON line per invocation, filterable with a CloudWatch Logs JSON pattern.

    Fixed fields only: never a payload value, table row, host or error message. The caller passes a registered
    action name or the fixed token "unknown". `response_bytes` (the measured Function-URL envelope size) is
    emitted only when passed, so a call without it keeps the original eight-key line. An answer of 500 or above also
    carries the HandledFailures count.
    """
    line: dict[str, Any] = {
        "event": "ducklake_invocation",
        "function": function,
        "action": action,
        "status": status,
        "connect_ms": connect_ms,
        "connect_reused": connect_reused,
        "reopened": reopened,
        "elapsed_ms": round(elapsed_ms, 2),
    }
    if response_bytes is not None:
        line["response_bytes"] = response_bytes
    add_handled_failure(line, status)
    print(json.dumps(line, separators=(",", ":")))


def _usage() -> tuple[float, float, int, int]:
    import resource  # noqa: PLC0415 -- POSIX only, and only a recorded connect needs it

    used = resource.getrusage(resource.RUSAGE_SELF)
    return time.perf_counter(), used.ru_utime + used.ru_stime, used.ru_majflt, used.ru_inblock


@contextmanager
def connect_step(name: str) -> Iterator[None]:
    """Time one step of a catalog connect; does nothing outside record_connect, so scripts and churn threads pay nothing.

    Wall time well above CPU time is waiting. `disk_kb` (ru_inblock, 512-byte blocks) and `major_faults` say whether the
    step read files from storage while it waited. A step that raises is still recorded.
    """
    steps = _connect_steps.get()
    if steps is None:
        yield
        return
    start = _usage()
    try:
        yield
    finally:
        wall, cpu, faults, blocks = (now - then for now, then in zip(_usage(), start, strict=True))
        steps.append(
            {
                "step": name,
                "ms": round(wall * 1000),
                "cpu_ms": round(cpu * 1000),
                "disk_kb": round(blocks / 2),
                "major_faults": round(faults),
            }
        )


@contextmanager
def record_connect(slot: str) -> Iterator[None]:
    """Record every connect_step inside the block and print them as one compact JSON line, also when the connect raises.

    `process_connects` counts this process's earlier connects: 0 is a new copy's first. Fixed step names and integers
    only: never a parameter value, host, login or error message.
    """
    global _process_connects
    steps: list[dict[str, Any]] = []
    token = _connect_steps.set(steps)
    start, ok = time.perf_counter(), False
    try:
        yield
        ok = True
    finally:
        _connect_steps.reset(token)
        line = {
            "event": "ducklake_connect",
            "function": os.environ.get("AWS_LAMBDA_FUNCTION_NAME") or "unknown",
            "slot": slot,
            "ok": ok,
            "process_connects": _process_connects,
            "total_ms": round((time.perf_counter() - start) * 1000),
            "steps": steps,
        }
        _process_connects += 1
        print(json.dumps(line, separators=(",", ":")), flush=True)
