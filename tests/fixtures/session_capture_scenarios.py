"""The session_capture port's oracle (Decision 300 cl.3): each scenario's expected facts, stated once and vendor neutral,
and each adapter's encoding of it in its own evidence. A later adapter adds ENCODINGS and GAPS entries, never a scenario
that only it can meet. The suite is tests/turn_capture/test_session_capture_conformance.py.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Callable

from src.persona_backends import events as ev
from tests.fixtures.turn_capture_corpus import assistant, make_files, prompt, text_block
from tests.fixtures.turn_capture_litellm_cases import HOST_RUN, T0, call, rec

CALLS: dict[str, tuple[tuple[int, int, int, int], ...]] = {
    "one_call": ((100, 20, 5, 3),),
    "two_calls": ((100, 20, 5, 3), (50, 10, 0, 7)),
}
_TOKENS = ("tokens_input", "tokens_output", "tokens_cache_read", "tokens_cache_creation")
_TYPES = frozenset({"model_call", "turn"})
SCENARIOS: dict[str, dict[str, Any]] = {
    name: {
        "session_open": 1,
        "session_close": 1,
        "model_calls": len(calls),
        "tokens": {token: sum(c[i] for c in calls) for i, token in enumerate(_TOKENS)},
        "observation_types": _TYPES,
    }
    for name, calls in CALLS.items()
}
GAPS: dict[str, frozenset[str]] = {
    "claude_code_transcript": frozenset(),
    "litellm_events": frozenset({"turn"}),
}

_PIN = T0 * 1000
_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def _transcript(calls: tuple[tuple[int, int, int, int], ...], *, ended: bool, trailing_prompt: bool = False) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    t = 1.0
    for i, counts in enumerate(calls, 1):
        records.append(prompt(f"u{i}", t, f"p{i}", f"prompt {i}"))
        records.append(assistant(f"a{i}", t + 1, f"m{i}", [text_block("reply")], usage=dict(zip(_USAGE_KEYS, counts))))
        t += 2
    if trailing_prompt:
        n = len(calls) + 1
        records.append(prompt(f"u{n}", t, f"p{n}", f"prompt {n}"))
    return {"files": make_files(records), "ended": ended}


def _events(calls: tuple[tuple[int, int, int, int], ...], *, end: bool) -> dict[str, Any]:
    turns = []
    for n, counts in enumerate(calls, 1):
        at = 100 * n
        record = dataclasses.asdict(rec(at=at, reasoning_tokens=None, **dict(zip(_TOKENS, counts))))
        turns.append(
            ev.turn_record(
                turn=n,
                role="primary",
                attempts=[ev.attempt_dict(call(at=at))],
                attempts_known=True,
                probe_turn=0,
                record=record,
                failed_over=False,
                finish_reason="stop",
                tool_calls=[],
                tool_result_bytes=[],
                kind="terminal_valid",
                revision=0,
                message=None,
                started_at_ms=_PIN + at,
                ended_at_ms=_PIN + at + 100,
            )
        )
    head = ev.header("c.yaml", "fixture_persona", 3, "d" * 64, "e" * 64, _PIN)
    final = ev.end_record("success", None, len(turns), 0, _PIN + 900) if end else None
    return {"events": {"header": head, "turns": turns, "end": final}, "host": HOST_RUN.encode()}


def _prefix_events() -> dict[str, Any]:
    evidence = _events(CALLS["two_calls"][:1], end=False)
    del evidence["events"]["end"]
    return evidence


ENCODINGS: dict[tuple[str, str], Callable[[], dict[str, Any]]] = {
    ("claude_code_transcript", name): (lambda calls=calls: _transcript(calls, ended=True)) for name, calls in CALLS.items()
}
ENCODINGS.update({("litellm_events", name): (lambda calls=calls: _events(calls, end=True)) for name, calls in CALLS.items()})
PREFIXES: dict[tuple[str, str], Callable[[], dict[str, Any]]] = {
    ("claude_code_transcript", "two_calls"): lambda: _transcript(CALLS["two_calls"][:1], ended=False, trailing_prompt=True),
    ("litellm_events", "two_calls"): _prefix_events,
}
