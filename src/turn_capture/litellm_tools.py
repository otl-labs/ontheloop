"""The litellm tool_call observations: one open and one close row per tool call a persona made (pure).

Stdlib plus src.turn_capture only; imports neither litellm_producer nor litellm_transcripts. Rules:
LM-9 rows: for each events turn whose message.tool_calls is a non-empty list, one open and one close row per call i
     (0-based, message order), observation_type tool_call, name the call's function.name (else NULL and
     tool_call_unnamed). entity_ref '<session>/call/<turn>/tool/<i>', never the provider id, which can repeat in a run.
     external_ref is the hung-on model_call row's entity_ref, the call's tool_input block index and the row role, so a
     repeated provider response id repeats external_ref too (no grain conflict: entity_ref differs); a turn with no
     model_call row uses '<entity_ref>/tool_call_open|close' and counts tool_call_unjoined. parent NULL (no turn rows).
     The reply to a call made in events turn N is logged at content turn N+1 (the backend appends the replies after
     turn N's record).
LM-10 timing: open at turn N's ended_at_ms (the model response, before tools ran); close at turn N+1's started_at_ms,
     else the end record's ended_at_ms, else the open time with tool_call_unclosed_time.
LM-11 close outcome, first rule that applies: a read_tree call whose paired reads record (the k-th read_tree call pairs
     with the turn's k-th record; unequal counts pair none and count tool_reads_unpaired) is not ok -> error, basis
     reads; else, with content, the reply text 'error:' -> error, 'refused:' -> blocked, else success, basis text; else
     basis events: call i < len(tool_result_bytes) -> success, otherwise interrupted with output_capture no_result.
     Known limit: on the events basis every text-only error reply (unknown tool, read_input errors, the budget refusal)
     reads success (rec-6439 records outcomes at the backend).
LM-12 every close but the interrupted one carries output_capture unavailable and no output_bytes, output_sha256 or
     output_lines: the reply text is never in the public rows file (Decision 290 cl.2), only in the private transcript.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from src.turn_capture.observations import OBSERVATION_COLUMNS
from src.turn_capture.refs import litellm_tool_ref, role_ref
from src.turn_capture.transcripts import canonical_json

# The reply prefixes of src/persona_backends (repo_read, read_input, litellm_backend and budget_notice.REFUSAL).
ERROR_PREFIX = "error:"
REFUSED_PREFIX = "refused:"


def _is_int(value: Any) -> bool:
    return type(value) is int


def calls_of(turn: Any) -> list[Any]:
    """The tool calls of one events turn's message, in message order."""
    message = turn.get("message") if isinstance(turn, dict) else None
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    return calls if isinstance(calls, list) else []


def text_parts(message: dict[str, Any]) -> list[tuple[str, str]]:
    """LT-1's blocks before the tool_input ones: thinking in reasoning_visibility's order, then the response."""
    blocks = message.get("thinking_blocks")
    blocks = [b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
    texts = [b["thinking"] for b in blocks if isinstance(b.get("thinking"), str) and b["thinking"]]
    reasoning = message.get("reasoning_content")
    parts: list[tuple[str, str]] = [("thinking", t) for t in texts]
    if not texts and not blocks and isinstance(reasoning, str) and reasoning:
        parts.append(("thinking", reasoning))
    if isinstance(message.get("content"), str) and message["content"]:
        parts.append(("response", message["content"]))
    return parts


def tool_input_indices(message: dict[str, Any]) -> list[int]:
    """The LT-3 block index of each call's tool_input block, in call order."""
    first = len(text_parts(message))
    return list(range(first, first + len(calls_of({"message": message}))))


def call_id(call: Any) -> str | None:
    value = call.get("id") if isinstance(call, dict) else None
    return value if isinstance(value, str) else None


def _name(call: Any) -> str | None:
    function = call.get("function") if isinstance(call, dict) else None
    name = function.get("name") if isinstance(function, dict) else None
    return name if isinstance(name, str) else None


def _replies(content: str | None) -> dict[tuple[int, str], str]:
    """(content turn, tool_call_id) -> the first role tool line's text; unreadable lines are the transcripts' concern."""
    replies: dict[tuple[int, str], str] = {}
    for piece in (content or "").split("\n"):
        try:
            line = json.loads(piece)
        except ValueError:
            continue
        message = line.get("message") if isinstance(line, dict) else None
        if not isinstance(message, dict) or message.get("role") != "tool" or not _is_int(line.get("turn")):
            continue
        ident, text = message.get("tool_call_id"), message.get("content")
        if isinstance(ident, str) and isinstance(text, str):
            replies.setdefault((line["turn"], ident), text)
    return replies


def _paired_reads(turn: dict[str, Any], calls: list[Any], diag: Any) -> dict[int, Any]:
    """Call index -> its reads record's result, for read_tree calls only."""
    reads = turn.get("reads") or []
    indices = [i for i, call in enumerate(calls) if _name(call) == "read_tree"]
    if len(indices) != len(reads):
        diag["tool_reads_unpaired"] += 1
        return {}
    return {i: read.get("result") if isinstance(read, dict) else None for i, read in zip(indices, reads, strict=True)}


def _outcome(turn: dict[str, Any], index: int, reads: dict[int, Any], reply: str | None) -> tuple[str, str, str]:
    """(outcome, outcome_basis, output_capture) under LM-11 and LM-12."""
    if index in reads and reads[index] != "ok":
        return "error", "reads", "unavailable"
    if reply is not None:
        if reply.startswith(ERROR_PREFIX):
            return "error", "text", "unavailable"
        if reply.startswith(REFUSED_PREFIX):
            return "blocked", "text", "unavailable"
        return "success", "text", "unavailable"
    if index < len(turn.get("tool_result_bytes") or []):
        return "success", "events", "unavailable"
    return "interrupted", "events", "no_result"


def _closed_at(build: Any, turn: dict[str, Any], following: dict[str, Any] | None, opened: datetime) -> datetime:
    if following is not None and _is_int(following.get("started_at_ms")):
        return build.when(following["started_at_ms"])
    if build.end is not None and _is_int(build.end.get("ended_at_ms")):
        return build.when(build.end["ended_at_ms"])
    build.diag["tool_call_unclosed_time"] += 1
    return opened


def tool_rows(build: Any, refs: dict[int, Any], content: str | None) -> list[dict[str, Any]]:
    """LM-9..LM-12 rows; ordinals follow the build's model_call rows (build.emitted)."""
    turns = {t["turn"]: t for t in build.turns if _is_int(t.get("turn"))}
    replies = _replies(content)
    rows: list[dict[str, Any]] = []
    for number, turn in turns.items():
        calls = calls_of(turn)
        if not calls:
            continue
        opened = build.when(turn["ended_at_ms"])
        closed = _closed_at(build, turn, turns.get(number + 1), opened)
        hung = refs.get(number)
        model_row = None if hung is None else hung.success or hung.last
        reads = _paired_reads(turn, calls, build.diag)
        indices = tool_input_indices(turn["message"])
        for i, call in enumerate(calls):
            entity = litellm_tool_ref(build.session, number, i)
            name, ident = _name(call), call_id(call)
            if name is None:
                build.diag["tool_call_unnamed"] += 1
            if model_row is None:
                build.diag["tool_call_unjoined"] += 1
            reply = None if ident is None else replies.get((number + 1, ident))
            outcome, basis, capture = _outcome(turn, i, reads, reply)
            meta = {"turn": number, "timing": "round", "round_calls": len(calls)}
            if ident is not None:
                meta["tool_call_id"] = ident
            for kind, when in (("open", opened), ("close", closed)):
                role = f"tool_call_{kind}"
                row: dict[str, Any] = dict.fromkeys(OBSERVATION_COLUMNS)
                row.update(
                    event_kind=kind,
                    event_timestamp=when,
                    session_started_at=build.pin,
                    source_ordinal=build.emitted + len(rows) + 1,
                    external_ref=f"{entity}/{role}"
                    if model_row is None
                    else role_ref(model_row["entity_ref"], indices[i], role),
                    entity_ref=entity,
                    session_ref=build.session,
                    producer=build.ctx.producer,
                    producer_version=build.ctx.producer_version,
                    parser_version=build.ctx.parser_version,
                    observation_type="tool_call",
                    name=name,
                    sequence=i,
                )
                if kind == "open":
                    row["model"] = None if model_row is None else model_row.get("model")
                    row["metadata"] = canonical_json(meta)
                else:
                    row.update(
                        outcome=outcome, output_capture=capture, metadata=canonical_json(meta | {"outcome_basis": basis})
                    )
                rows.append({k: v for k, v in row.items() if v is not None})
    return rows
