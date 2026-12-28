"""The litellm transcript mapper: a run's events file plus its content.jsonl map to telemetry_transcripts rows (pure).

Stdlib plus src.turn_capture only. A separate output from litellm_producer.map_run (whose batches and golden are
unchanged): transcript rows are private content and never enter the public rows file. Rules:
LT-1 assistant rows: each events turn's message hangs on that turn's successful non-probe model_call row (else the
     turn's last non-probe model_call row of any outcome, else no rows and assistant_turn_unmapped). Thinking in
     reasoning_visibility's order, then the response, then one tool_input per tool call (canonical_json of the parsed
     arguments, the form claude_code stores); an empty payload yields no row.
LT-2 content lines: every non-assistant line hangs on the LAST non-probe model_call row of its turn. system keeps only a
     line whose UTF-8 sha256 is the header's rendered_prompt_sha256; the first user line before any assistant line is
     the prompt (origin harness: an unattended run's opening message is host-built); any later user line is a repair
     (system, harness); tool lines are tool_result (origin tool; harness-authored tool texts keep it until rec-6439),
     and reference the tool_call of the call in events turn N-1 their tool_call_id names (the model_call row when none
     does, counted tool_result_unmatched).
     Assistant lines are counted (content_assistant_lines), never rows: the events carry them.
LT-3 refs: assistant blocks '<model_call entity_ref>#<n>' (n consecutive from 0 per call), content lines
     '<session ref>/content/<seq>'; observation_ref is the model_call entity_ref, except a tool_result row's, which is
     its tool_call's entity_ref; timestamp, ordinal and model stay the hung-on content-turn model_call row's.
     Order: by that row's ordinal, then content lines by seq, then assistant blocks by n.
LT-4 loss is typed in diagnostics: content_absent, content_unreadable_line, content_seq_gap, content_log_short,
     content_turn_unmapped, assistant_turn_unmapped, system_hash_mismatch, tool_arguments_not_json,
     tool_result_unmatched (a fallback, not a transcript_stage loss class). Never raises on
     content input; ProducerHalt propagates as map_run's does.
LT-5 a withheld content_policy yields withheld_by_policy omission rows. LT-6 payloads are scrubbed before hash and size.
LT-7 deterministic; PRODUCER_VERSION and PARSER_VERSION are the producer's.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from src.turn_capture import litellm_tools
from src.turn_capture.litellm_producer import (
    PARSER_VERSION,
    PRODUCER,
    PRODUCER_VERSION,
    CallRefs,
    Deferred,
    Refused,
    call_refs,
)
from src.turn_capture.refs import litellm_tool_ref, transcript_ref
from src.turn_capture.transcripts import TRANSCRIPT_COLUMNS, Ctx, canonical_json, payload_columns

_ROLES = frozenset({"system", "user", "assistant", "tool"})


@dataclass
class Transcripts:
    rows: list[dict[str, Any]]
    diagnostics: Counter[str] = field(default_factory=Counter)


def _is_int(value: Any) -> bool:
    return type(value) is int


def _row(
    ctx: Ctx,
    refs: CallRefs,
    call: dict[str, Any],
    ref: str,
    purpose: str,
    origin: str,
    text: str,
) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(TRANSCRIPT_COLUMNS)
    row.update(
        event_kind="point",
        event_timestamp=call["event_timestamp"],
        session_started_at=refs.pin,
        source_ordinal=call["source_ordinal"],
        external_ref=ref,
        entity_ref=ref,
        session_ref=refs.session,
        observation_ref=call["entity_ref"],
        producer=PRODUCER,
        producer_version=PRODUCER_VERSION,
        parser_version=PARSER_VERSION,
        purpose=purpose,
        origin=origin,
        content_truncated=False,
        model=call.get("model") if isinstance(call.get("model"), str) else None,
    )
    row.update(payload_columns(ctx, text))
    return {k: v for k, v in row.items() if v is not None}


def _arguments(call: Any, diag: Counter[str]) -> str:
    function = call.get("function") if isinstance(call, dict) else None
    arguments = function.get("arguments") if isinstance(function, dict) else None
    if isinstance(arguments, str):
        try:
            return canonical_json(json.loads(arguments))
        except ValueError:
            pass
    diag["tool_arguments_not_json"] += 1
    return canonical_json(arguments)


def _assistant_parts(message: dict[str, Any], diag: Counter[str]) -> list[tuple[str, str]]:
    calls = litellm_tools.calls_of({"message": message})
    return litellm_tools.text_parts(message) + [("tool_input", _arguments(c, diag)) for c in calls]


def _tool_refs(events: Any, session: str) -> dict[tuple[int, str], str]:
    """(content turn, tool_call_id) -> the tool_call entity_ref: a reply to a call of turn N is logged at turn N+1."""
    refs: dict[tuple[int, str], str] = {}
    for turn in events.get("turns") or []:
        if not isinstance(turn, dict) or not _is_int(turn.get("turn")):
            continue
        for i, call in enumerate(litellm_tools.calls_of(turn)):
            ident = litellm_tools.call_id(call)
            if ident is not None:
                refs.setdefault((turn["turn"] + 1, ident), litellm_tool_ref(session, turn["turn"], i))
    return refs


def _lines(content: str, diag: Counter[str]) -> list[dict[str, Any]]:
    """The valid content lines in log order; every other line is typed, and a seq that is not 1..n is a gap."""
    pieces = content.split("\n")
    if pieces and pieces[-1] == "":
        pieces.pop()
    valid: list[dict[str, Any]] = []
    seqs: list[Any] = []
    for piece in pieces:
        try:
            line = json.loads(piece)
        except ValueError:
            line = None
        seqs.append(line.get("seq") if isinstance(line, dict) and _is_int(line.get("seq")) else None)
        message = line.get("message") if isinstance(line, dict) else None
        ok = (
            isinstance(message, dict)
            and message.get("role") in _ROLES
            and _is_int(line.get("seq"))
            and _is_int(line.get("turn"))
            and (message["role"] == "assistant" or isinstance(message.get("content"), str))
        )
        if ok:
            valid.append(line)
        else:
            diag["content_unreadable_line"] += 1
    if seqs != list(range(1, len(pieces) + 1)):
        diag["content_seq_gap"] += 1
    return valid


def _content_rows(ctx: Ctx, refs: CallRefs, events: Any, lines: list[dict[str, Any]], diag: Counter[str]) -> list:
    header, tools = events["header"], _tool_refs(events, refs.session)
    out: list[tuple[tuple[int, int, int, int], dict[str, Any]]] = []
    seen_assistant = prompted = False
    for line in lines:
        message, seq = line["message"], line["seq"]
        role = message["role"]
        if role == "assistant":
            seen_assistant = True
            diag["content_assistant_lines"] += 1
            continue
        turn = refs.turns.get(line["turn"])
        if role == "user" and not seen_assistant and not prompted:
            prompted, purpose, origin = True, "prompt", "harness"
        elif role == "user":
            purpose, origin = "system", "harness"
        elif role == "system":
            purpose, origin = "system", "harness"
        else:
            purpose, origin = "tool_result", "tool"
        if turn is None:
            diag["content_turn_unmapped"] += 1
            continue
        text = message["content"]
        if role == "system":
            try:
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            except UnicodeEncodeError:
                digest = None
            if digest != header.get("rendered_prompt_sha256"):
                diag["system_hash_mismatch"] += 1
                continue
        if text == "":
            continue
        call = turn.last
        row = _row(ctx, refs, call, f"{refs.session}/content/{seq}", purpose, origin, text)
        if purpose == "tool_result":
            ident = message.get("tool_call_id")
            tool = tools.get((line["turn"], ident)) if isinstance(ident, str) else None
            if tool is None:
                diag["tool_result_unmatched"] += 1
            else:
                row["observation_ref"] = tool
        out.append(((call["source_ordinal"], 0, seq, 0), row))
    return out


def map_transcripts(events: Any, host_run: bytes | None, content: str | None) -> Transcripts | Deferred | Refused:
    refs = call_refs(events, host_run)
    if not isinstance(refs, CallRefs):
        return refs
    diag: Counter[str] = Counter()
    ctx = Ctx(PRODUCER, PRODUCER_VERSION, PARSER_VERSION, refs.pin, "unknown", 0, None, refs.host.content_policy)
    keyed: list[tuple[tuple[int, int, int, int], dict[str, Any]]] = []
    for turn in (t for t in events.get("turns") or [] if isinstance(t, dict) and isinstance(t.get("message"), dict)):
        number = turn.get("turn")
        entry = refs.turns.get(number) if type(number) is int else None
        if entry is None:
            diag["assistant_turn_unmapped"] += 1
            continue
        call = entry.success or entry.last
        parts = _assistant_parts(turn["message"], diag)
        for n, (purpose, text) in enumerate(parts):
            ref = transcript_ref(call["entity_ref"], n)
            keyed.append(((call["source_ordinal"], 1, n, 0), _row(ctx, refs, call, ref, purpose, "agent", text)))
    if content is None:
        diag["content_absent"] += 1
    else:
        lines = _lines(content, diag)
        keyed += _content_rows(ctx, refs, events, lines, diag)
        logged = max((line["turn"] for line in lines), default=0)
        if logged < max(refs.turns, default=0):
            diag["content_log_short"] += 1
    keyed.sort(key=lambda item: item[0][:3])
    return Transcripts([row for _, row in keyed], diag)
