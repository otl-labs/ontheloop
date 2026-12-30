"""Run record types for the litellm persona backend: plain dicts, written atomically to one events file.

No telemetry row shape lives here; the producer plan (rec-5396) maps this file (Decision 221 cl.7). Declared losses this
file cannot hold: a run killed before its header is written (during MCP bridge startup) leaves no events file; a
warehouse_read run refused for want of an MCP server leaves none either (no call is made); and any process exit before a
turn record lands (runner lost, job timeout, an OSError from write_atomic) loses that turn's attempts (LL-3 prefix rule).
The header is written once and is final at its first write, so a partial file is a prefix of the final one. A cold-start
probe's attempt entry (raised or cancelled) carries attempt 0, a value no call takes (a call's per-role counter starts at
1); an asserted probe stays a probe_record whose CallRecord carries attempt 1.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Capture:
    """Filled by the transport (duck typed; this package imports nothing under scripts) so a deadline loses no attempt."""

    filled: bool = False
    attempts: list[Any] = field(default_factory=list)
    in_flight: Any = None
    record: Any = None
    probe_record: Any = None


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False)


def input_sha256(materialised_input: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(materialised_input).encode("utf-8")).hexdigest()


def tools_sha256(tools: list[dict[str, Any]]) -> str:
    return hashlib.sha256(canonical_json(tools).encode("utf-8")).hexdigest()


def header(
    contract_path: str,
    persona: str,
    contract_version: int,
    prompt_sha256: str,
    input_hash: str,
    started_at_ms: int,
    tools_sha256: str | None = None,
) -> dict[str, Any]:
    return {
        "schema": 2,
        "backend": "litellm",
        "contract_path": contract_path,
        "persona": persona,
        "contract_version": contract_version,
        "rendered_prompt_sha256": prompt_sha256,
        "input_sha256": input_hash,
        "started_at_ms": started_at_ms,
        "tools_sha256": tools_sha256,
    }


def attempt_dict(attempt: Any) -> dict[str, Any]:
    return {
        "role": attempt.role,
        "model": attempt.model,
        "attempt": attempt.attempt,
        "outcome": attempt.outcome,
        "latency_ms": attempt.latency_ms,
        "provider": attempt.provider,
        "billing_shape": attempt.billing_shape,
        "started_at_ms": attempt.started_at_ms,
    }


def cancelled_dict(in_flight: Any, latency_ms: int) -> dict[str, Any]:
    return {**attempt_dict(in_flight), "outcome": "cancelled", "latency_ms": latency_ms}


def turn_record(
    *,
    turn: int,
    role: str,
    attempts: list[dict[str, Any]],
    attempts_known: bool,
    probe_turn: int,
    record: dict[str, Any] | None,
    failed_over: bool,
    finish_reason: str | None,
    tool_calls: list[str],
    tool_result_bytes: list[int],
    kind: str,
    revision: int,
    message: dict[str, Any] | None,
    started_at_ms: int,
    ended_at_ms: int,
    probe_record: dict[str, Any] | None = None,
    reads: list[dict[str, Any]] | None = None,
    input_reads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    record = {
        "turn": turn,
        "role": role,
        "attempts": attempts,
        "attempts_known": attempts_known,
        "probe_turn": probe_turn,
        "record": record,
        "failed_over": failed_over,
        "finish_reason": finish_reason,
        "tool_calls": tool_calls,
        "tool_result_bytes": tool_result_bytes,
        "kind": kind,
        "revision": revision,
        "message": message,
        "started_at_ms": started_at_ms,
        "ended_at_ms": ended_at_ms,
        "probe_record": probe_record,
    }
    if reads:
        record["reads"] = list(reads)
    if input_reads:
        record["input_reads"] = list(input_reads)
    return record


def end_record(
    outcome: str,
    failure: str | None,
    turns_used: int,
    revisions_used: int,
    ended_at_ms: int,
    error: str | None = None,
    wrap_up: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "outcome": outcome,
        "failure": failure,
        "turns_used": turns_used,
        "revisions_used": revisions_used,
        "ended_at_ms": ended_at_ms,
    }
    if error is not None:
        record["error"] = error
    if wrap_up is not None:
        record["wrap_up"] = wrap_up
    return record


def write_atomic(path: Path, head: dict[str, Any], turns: list[dict[str, Any]], end: dict[str, Any] | None) -> None:
    document = {"header": head, "turns": turns, "end": end}
    tmp = Path(f"{path}.tmp")
    tmp.write_text(json.dumps(document, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def content_path(events_path: Path) -> Path:
    return Path(events_path).with_name("content.jsonl")


class ContentLog:
    """Append-only content.jsonl writer: flushed per line, never raises, disables itself on the first failure."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.seq = 0
        self.disabled = False
        self._handle: Any = None

    def append(self, message: dict[str, Any], turn: int, revision: int) -> None:
        if self.disabled:
            return
        try:
            line = json.dumps({"seq": self.seq + 1, "turn": turn, "revision": revision, "message": message})
            if self._handle is None:
                self._handle = self.path.open("a", encoding="utf-8")
            self._handle.write(line + "\n")
            self._handle.flush()
            self.seq += 1
        except Exception:  # noqa: BLE001 -- capture never fails a run: any error disables the log
            self.disabled = True
            self.close()

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                handle.close()
            except Exception:  # noqa: BLE001, S110 -- closing a broken log is best effort
                pass
