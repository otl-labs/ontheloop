"""The session_capture port's oracle (Decision 300 cl.3): each scenario's expected facts, stated once and vendor neutral,
and each adapter's encoding of it in its own evidence. A later adapter adds ENCODINGS and GAPS entries, never a scenario
that only it can meet. The suite is tests/turn_capture/test_session_capture_conformance.py.

A scenario's content fact is the multiset of (purpose, origin, stored text) over the purposes it names in content_classes.
Origin is None for prompt only: a prompt's author is a property of the runtime (a person typing in a session, a host-built
opening message in an unattended persona run); every other class has one author whatever the runtime.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any, Callable

from src.persona_backends import events as ev
from tests.fixtures.turn_capture_corpus import (
    assistant,
    make_files,
    prompt,
    text_block,
    thinking_block,
    tool_result,
    tool_use_block,
)
from tests.fixtures.turn_capture_litellm_cases import HOST_RUN, T0, call, rec
from tests.fixtures.turn_capture_v8_cases import sidecar

CALLS: dict[str, tuple[tuple[int, int, int, int], ...]] = {
    "one_call": ((100, 20, 5, 3),),
    "two_calls": ((100, 20, 5, 3), (50, 10, 0, 7)),
    "tool_round": ((100, 20, 5, 3), (50, 10, 0, 7)),
}
TOKENS = ("tokens_input", "tokens_output", "tokens_cache_read", "tokens_cache_creation")
SYSTEM = "You are the persona."
TOOL_INPUT = {"mode": "lines", "blob": "notes"}
CANONICAL_TOOL_INPUT = '{"blob":"notes","mode":"lines"}'
_BASE_TYPES = frozenset({"model_call", "turn"})
_STATED = {
    "one_call": (
        frozenset({"system", "prompt", "thinking", "response"}),
        [
            ("system", "harness", SYSTEM),
            ("prompt", None, "prompt 1"),
            ("thinking", "agent", "pondering 1"),
            ("response", "agent", "reply 1"),
        ],
    ),
    "two_calls": (
        frozenset({"thinking", "response"}),
        [
            ("thinking", "agent", "pondering 1"),
            ("response", "agent", "reply 1"),
            ("thinking", "agent", "pondering 2"),
            ("response", "agent", "reply 2"),
        ],
    ),
    "tool_round": (
        frozenset({"system", "prompt", "thinking", "response", "tool_input", "tool_result"}),
        [
            ("system", "harness", SYSTEM),
            ("prompt", None, "prompt 1"),
            ("thinking", "agent", "pondering 1"),
            ("tool_input", "agent", CANONICAL_TOOL_INPUT),
            ("tool_result", "tool", "file text"),
            ("response", "agent", "reply 2"),
        ],
    ),
}
SCENARIOS: dict[str, dict[str, Any]] = {
    name: {
        "session_open": 1,
        "session_close": 1,
        "model_calls": len(calls),
        "tokens": {token: sum(c[i] for c in calls) for i, token in enumerate(TOKENS)},
        "observation_types": _BASE_TYPES | ({"tool_call"} if name == "tool_round" else frozenset()),
        "content_classes": _STATED[name][0],
        "content": sorted(_STATED[name][1], key=repr),
    }
    for name, calls in CALLS.items()
}
GAPS: dict[str, frozenset[str]] = {
    "claude_code_transcript": frozenset(),
    # tool_call is a producer gap (map_run emits no tool_call row, so no parser bump); the evidence carries tool calls.
    "litellm_events": frozenset({"turn", "tool_call"}),
}
STATEFUL: dict[str, bool] = {"claude_code_transcript": True, "litellm_events": False}

_PIN = T0 * 1000
_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
_TOOL_CALL = {"id": "call_1", "type": "function", "function": {"name": "read_input", "arguments": json.dumps(TOOL_INPUT)}}
_REPLIES: dict[str, list[dict[str, Any]]] = {
    "one_call": [{"role": "assistant", "content": "reply 1", "reasoning_content": "pondering 1"}],
    "two_calls": [
        {"role": "assistant", "content": "reply 1", "reasoning_content": "pondering 1"},
        {"role": "assistant", "content": "reply 2", "reasoning_content": "pondering 2"},
    ],
    "tool_round": [
        {"role": "assistant", "reasoning_content": "pondering 1", "tool_calls": [_TOOL_CALL]},
        {"role": "assistant", "content": "reply 2"},
    ],
}
_SENT: dict[str, list[tuple[dict[str, Any], int]]] = {
    "one_call": [],
    "two_calls": [({"role": "assistant", "content": "reply 1"}, 2), ({"role": "user", "content": "prompt 2"}, 2)],
    "tool_round": [
        ({"role": "assistant", "tool_calls": [_TOOL_CALL]}, 2),
        ({"role": "tool", "tool_call_id": "call_1", "content": "file text"}, 2),
    ],
}


def _transcript(
    name: str, calls: tuple[tuple[int, int, int, int], ...], *, ended: bool, trailing_prompt: bool = False
) -> dict[str, Any]:
    records: list[dict[str, Any]] = [prompt("m0", 0.5, "p1", SYSTEM, isMeta=True)]
    t = 1.0
    for i, counts in enumerate(calls, 1):
        usage = dict(zip(_USAGE_KEYS, counts))
        if name == "tool_round":
            if i == 1:
                records.append(prompt("u1", t, "p1", "prompt 1"))
                blocks = [thinking_block("pondering 1"), tool_use_block("t1", "read_input", TOOL_INPUT)]
                records.append(assistant("a1", t + 1, "m1", blocks, usage=usage, stop_reason="tool_use"))
                records.append(tool_result("r1", t + 1.5, "t1", "file text", pid="p1"))
            else:
                records.append(assistant("a2", t + 1, "m2", [text_block("reply 2")], usage=usage))
        else:
            records.append(prompt(f"u{i}", t, f"p{i}", f"prompt {i}"))
            blocks = [thinking_block(f"pondering {i}"), text_block(f"reply {i}")]
            records.append(assistant(f"a{i}", t + 1, f"m{i}", blocks, usage=usage))
        t += 2
    if trailing_prompt:
        n = len(calls) + 1
        records.append(prompt(f"u{n}", t, f"p{n}", f"prompt {n}"))
    return {"files": make_files(records), "ended": ended}


def _content_log(name: str) -> str:
    lines = [({"role": "system", "content": SYSTEM}, 1), ({"role": "user", "content": "prompt 1"}, 1), *_SENT[name]]
    with tempfile.TemporaryDirectory() as tmp:
        log = ev.ContentLog(Path(tmp) / "content.jsonl")
        for message, turn in lines:
            log.append(message, turn, 0)
        log.close()
        return log.path.read_text(encoding="utf-8")


def _events(name: str, calls: tuple[tuple[int, int, int, int], ...], *, end: bool) -> dict[str, Any]:
    turns = []
    for n, counts in enumerate(calls, 1):
        at = 100 * n
        record = dataclasses.asdict(rec(at=at, reasoning_tokens=None, **dict(zip(TOKENS, counts))))
        reply = _REPLIES[name][n - 1]
        turns.append(
            ev.turn_record(
                turn=n,
                role="primary",
                attempts=[ev.attempt_dict(call(at=at))],
                attempts_known=True,
                probe_turn=0,
                record=record,
                failed_over=False,
                finish_reason="tool_calls" if "tool_calls" in reply else "stop",
                tool_calls=[],
                tool_result_bytes=[],
                kind="terminal_valid",
                revision=0,
                message=reply,
                started_at_ms=_PIN + at,
                ended_at_ms=_PIN + at + 100,
            )
        )
    head = ev.header("c.yaml", "fixture_persona", 3, hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest(), "e" * 64, _PIN)
    final = ev.end_record("success", None, len(turns), 0, _PIN + 900) if end else None
    return {"events": {"header": head, "turns": turns, "end": final}, "host": HOST_RUN.encode(), "content": _content_log(name)}


def _prefix_events() -> dict[str, Any]:
    evidence = _events("two_calls", CALLS["two_calls"][:1], end=False)
    evidence["content"] = "".join(_content_log("two_calls").splitlines(keepends=True)[:2])
    return evidence


def withheld(name: str, evidence: dict[str, Any]) -> dict[str, Any]:
    """The same evidence under a withheld content policy: the claude_code host-run sidecar, the litellm host-run bytes."""
    if name == "litellm_events":
        return {**evidence, "host": HOST_RUN.replace('"content_policy": "full"', '"content_policy": "withheld"').encode()}
    files = {**evidence["files"], f"{_sid(evidence['files'])}/host-run.json": sidecar(policy="withheld")}
    return {**evidence, "files": files}


def _sid(files: dict[str, str]) -> str:
    return next(path for path in files if path.endswith(".jsonl")).removesuffix(".jsonl")


ENCODINGS: dict[tuple[str, str], Callable[[], dict[str, Any]]] = {
    ("claude_code_transcript", name): (lambda name=name, calls=calls: _transcript(name, calls, ended=True))
    for name, calls in CALLS.items()
}
ENCODINGS.update(
    {
        ("litellm_events", name): (lambda name=name, calls=calls: _events(name, calls, end=True))
        for name, calls in CALLS.items()
    }
)
PREFIXES: dict[tuple[str, str], Callable[[], dict[str, Any]]] = {
    (
        "claude_code_transcript",
        "two_calls",
    ): lambda: _transcript("two_calls", CALLS["two_calls"][:1], ended=False, trailing_prompt=True),
    ("litellm_events", "two_calls"): _prefix_events,
}
