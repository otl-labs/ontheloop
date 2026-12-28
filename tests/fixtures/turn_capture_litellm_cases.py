"""Golden corpus builders for the litellm producer: each case runs the real backend with a scripted fake transport.

The litellm twins of turn_capture_corpus.case_names and load_case. Stdlib plus the repo's own packages; no test_ prefix.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any
from unittest import mock

from scripts.llm.litellm_transport import TransportResult
from scripts.llm.litellm_wire import Attempt, CallRecord
from scripts.run_persona import _EventsFile
from src.persona_backends import RunAborted, run_persona
from src.persona_backends import events as ev
from src.persona_backends.events import write_atomic
from src.turn_capture import litellm_producer as lp
from src.turn_capture import litellm_transcripts as lt
from tests.fixtures.turn_capture_corpus import normalise
from tests.persona_backends import fakes

LITELLM_GOLDEN_DIR = Path(__file__).parent / "turn_capture" / "golden" / "litellm"
T0 = 1_767_225_600
FB = "warm_fetched_escape_hatch"
HOST_RUN = json.dumps(
    {
        "agent": "ci_rca",
        "content_policy": "full",
        "host": {
            "checkout_sha": "c" * 40,
            "event_name": "workflow_run",
            "job": "rca",
            "kind": "gha",
            "ref": "refs/heads/main",
            "repository": "example/repo",
            "retry_ordinal": 1,
            "run_attempt": "1",
            "run_id": "123456789",
            "sha": "a" * 40,
            "workflow_path": ".github/workflows/ci-rca.yml",
        },
        "project_ref": "example/project",
        "schema_version": 1,
    },
    sort_keys=True,
)
HOST_RUN_LOCAL = json.dumps(
    {
        "agent": "plan-critique",
        "content_policy": "full",
        "host": {"kind": "local", "run_id": "00000000000000000000000000000001", "runtime": "local_container"},
        "project_ref": "example/project",
        "schema_version": 1,
    },
    sort_keys=True,
)
READ = {"blob": "notes", "mode": "lines"}


def litellm_case_names() -> list[str]:
    return list(json.loads((LITELLM_GOLDEN_DIR / "index.json").read_text(encoding="utf-8"))["cases"])


def load_litellm_case(name: str) -> tuple[dict[str, str], list[dict[str, Any]]]:
    body = json.loads((LITELLM_GOLDEN_DIR / name).read_text(encoding="utf-8"))
    return body["files"], body["expected_rows"]


def call(role: str = "primary", outcome: str = "ok", n: int = 1, at: int = 100, provider: str = "deepseek") -> Attempt:
    return Attempt(role, "deepseek/deepseek-flash", n, outcome, 40, provider, "metered_marginal", T0 * 1000 + at)


def rec(role: str = "primary", n: int = 1, at: int = 100, **over: Any) -> CallRecord:
    base: dict[str, Any] = {
        "persona": "fixture_persona",
        "role": role,
        "provider": "deepseek",
        "requested_model": "deepseek/deepseek-flash",
        "model": "deepseek-v4-flash",
        "billing_shape": "metered_marginal",
        "thinking": "enabled",
        "reasoning_effort": "high",
        "tokens_input": 100,
        "tokens_output": 50,
        "tokens_cache_read": 20,
        "tokens_cache_creation": 0,
        "reasoning_tokens": 30,
        "attempt": n,
        "latency_ms": 40,
        "response_id": f"resp-{role}-{n}-{at}",
        "started_at_ms": T0 * 1000 + at,
        "responded_at_ms": T0 * 1000 + at + 40,
    }
    base.update(over)
    return CallRecord(**base)


def result(record: CallRecord, attempts: tuple[Attempt, ...], message: dict[str, Any] | None = None, **kw: Any) -> Any:
    content = kw.pop("content", fakes.VALID)
    tool_calls = kw.pop("tool_calls", [])
    return TransportResult(
        content,
        tool_calls,
        message or {"role": "assistant", "content": content},
        kw.pop("finish_reason", "tool_calls" if tool_calls else "stop"),
        record,
        attempts,
        kw.pop("failed_over", False),
        kw.pop("probe_record", None),
    )


def tool_result(record: CallRecord, attempts: tuple[Attempt, ...], message: dict[str, Any]) -> Any:
    calls = [{"id": "call_1", "type": "function", "function": {"name": "read_input", "arguments": json.dumps(READ)}}]
    return result(record, attempts, {**message, "tool_calls": calls}, content="", tool_calls=calls)


class Wall:
    def __init__(self) -> None:
        self.now = float(T0)

    def __call__(self) -> float:
        self.now += 0.05
        return self.now


def _run(script: list[Any], *, cut: bool = False) -> tuple[dict[str, Any], Path]:
    folder = Path(tempfile.mkdtemp())
    sink = _EventsFile(folder / "events.json")
    transport = fakes.CapturingTransport(script)

    async def go() -> None:
        try:
            await run_persona(
                fakes.FIXTURE,
                fakes.good_input(),
                None,
                "litellm",
                transport=transport,
                on_event=sink,
                clock=fakes.FakeClock(),
                wall=Wall(),
            )
        except RunAborted:
            pass

    if cut:
        real = asyncio.wait_for

        async def short(coro: Any, _limit: Any) -> Any:
            return await real(coro, 0.01)

        with mock.patch.object(asyncio, "wait_for", short):
            asyncio.run(go())
    else:
        asyncio.run(go())
    return json.loads((folder / "events.json").read_text(encoding="utf-8")), folder


def litellm_case_rows(files: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """A case's normalised map_run plus map_transcripts rows and the two mappers' summed diagnostics."""
    events, host_run = json.loads(files["events.json"]), files["host-run.json"].encode()
    content = files.get("content.jsonl")
    mapped, transcripts = lp.map_run(events, host_run, content), lt.map_transcripts(events, host_run, content)
    assert isinstance(mapped, lp.Mapped) and isinstance(transcripts, lt.Transcripts)
    rows = normalise([*mapped.batches, ("telemetry_transcripts", transcripts.rows)])
    return rows, dict(Counter(mapped.diagnostics) + Counter(transcripts.diagnostics))


def _bodies(events: dict[str, Any], host_run: str = HOST_RUN) -> dict[str, str]:
    events["header"]["contract_path"] = "tests/fixtures/persona_backends/fixture_persona.yaml"
    return {"events.json": json.dumps(events, sort_keys=True, indent=2) + "\n", "host-run.json": host_run}


def _single_call() -> dict[str, str]:
    message = {"role": "assistant", "content": fakes.VALID, "reasoning_content": "weighing the notes"}
    events, _ = _run([result(rec(), (call(),), message)])
    return _bodies(events)


def _local_container_run() -> dict[str, str]:
    message = {"role": "assistant", "content": fakes.VALID, "reasoning_content": "weighing the notes"}
    events, _ = _run([result(rec(), (call(),), message)])
    events["header"]["rendered_prompt_sha256"] = "0" * 63 + "1"  # low entropy: detect-secrets needs no .secrets.baseline entry
    return _bodies(events, HOST_RUN_LOCAL)


def _two_turn() -> tuple[Any, Any]:
    anthropic: dict[str, Any] = {
        "provider": "anthropic",
        "requested_model": "anthropic/claude-opus-5-5",
        "model": "claude-opus-5-5",
        "response_id": None,
        "tokens_cache_read": 0,
        "tokens_cache_creation": 64,
        "cache_creation_1h_tokens": 16,
        "cache_creation_5m_tokens": 48,
        "reasoning_tokens": None,
    }
    thinking = {"type": "thinking", "thinking": "a short summary of the thinking", "signature": "sig"}
    first = tool_result(
        rec(**anthropic), (call(provider="anthropic"),), {"role": "assistant", "content": "", "thinking_blocks": [thinking]}
    )
    second = result(rec(n=1, at=300, **anthropic), (call(provider="anthropic", at=300),))
    return first, second


def _anthropic_thinking() -> dict[str, str]:
    events, _ = _run(list(_two_turn()))
    return _bodies(events)


def _fail_over_probe() -> dict[str, str]:
    attempts = (call(outcome="outage", at=100), call(outcome="outage", n=2, at=200), call(FB, at=400))
    probe = rec(FB, at=300, response_id=None)
    events, _ = _run([result(rec(FB, at=400), attempts, failed_over=True, probe_record=probe)])
    return _bodies(events)


def _deadline_cancelled() -> dict[str, str]:
    flight = dataclasses.replace(call(n=2, outcome="cancelled", at=200), latency_ms=0)
    events, _ = _run([fakes.Fill((call(outcome="outage", at=100),), flight)], cut=True)
    return _bodies(events)


def _repair_loss_markers() -> dict[str, str]:
    two = (call(outcome="malformed_output", at=100), call(outcome="empty_output", n=2, at=150))
    script = [fakes.error("empty_output", two), result(rec(at=300), (call(at=300),))]
    events, _ = _run(script)
    return _bodies(events)


def _aborted_transport() -> dict[str, str]:
    events, _ = _run([RuntimeError("boom")])
    return _bodies(events)


def _partial_no_end() -> dict[str, str]:
    events, folder = _run(list(_two_turn()))
    write_atomic(folder / "partial.json", events["header"], events["turns"][:1], None)
    return _bodies(json.loads((folder / "partial.json").read_text(encoding="utf-8")))


SYSTEM = "You are the persona."
LOW_SHA = "0" * 63 + "1"  # low entropy: detect-secrets needs no .secrets.baseline entry
_READ_ARGS = '{"mode": "lines", "blob": "notes"}'


def _calls(*names: str) -> list[dict[str, Any]]:
    return [
        {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": _READ_ARGS}}
        for i, name in enumerate(names, 1)
    ]


def _authored_turn(n: int, at: int, message: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """One events turn authored as constants; its ok attempt and record are distinct per turn."""
    pin = T0 * 1000
    fields: dict[str, Any] = {
        "turn": n,
        "role": "primary",
        "attempts": [ev.attempt_dict(call(at=at))],
        "attempts_known": True,
        "probe_turn": 0,
        "record": dataclasses.asdict(rec(n=n, at=at)),
        "failed_over": False,
        "finish_reason": "stop",
        "tool_calls": [],
        "tool_result_bytes": [],
        "kind": "terminal_valid",
        "revision": 0,
        "message": message,
        "started_at_ms": pin + at,
        "ended_at_ms": pin + at + 100,
    }
    fields.update(extra)
    return ev.turn_record(**fields)


def _authored(turns: list[dict[str, Any]], sha: str, content: list[tuple[dict[str, Any], int]] | None) -> dict[str, str]:
    head = ev.header("c.yaml", "fixture_persona", 3, sha, "e" * 64, T0 * 1000)
    end = ev.end_record("success", None, len(turns), 0, T0 * 1000 + 900)
    files = _bodies({"header": head, "turns": turns, "end": end})
    if content is not None:
        log = ev.ContentLog(Path(tempfile.mkdtemp()) / "content.jsonl")
        for message, turn in content:
            log.append(message, turn, 0)
        log.close()
        files["content.jsonl"] = log.path.read_text(encoding="utf-8")
    return files


def _tool_turns(names: tuple[str, ...], sizes: list[int], result: str) -> list[dict[str, Any]]:
    asking = {"role": "assistant", "content": None, "tool_calls": _calls(*names)}
    first = _authored_turn(
        1,
        10,
        asking,
        finish_reason="tool_calls",
        kind="tool",
        tool_calls=list(names),
        tool_result_bytes=sizes,
        reads=[{"result": result}],
    )
    return [first, _authored_turn(2, 300, {"role": "assistant", "content": "done"})]


def _tool_round_outcomes() -> dict[str, str]:
    """error, refused, a successful read_tree and an interrupted call in one round: replies for the first three only."""
    turns = _tool_turns(("read_input", "read_input", "read_tree", "read_input"), [24, 70, 12], "ok")
    calls = turns[0]["message"]["tool_calls"]
    replies = ("error: blob 'x' is not declared", "refused: the turn budget's reserve is reached", "1: line one")
    content: list[tuple[dict[str, Any], int]] = [({"role": "user", "content": "go"}, 1)]
    content.append(({"role": "assistant", "tool_calls": calls}, 2))
    content += [({"role": "tool", "tool_call_id": c["id"], "content": t}, 2) for c, t in zip(calls, replies, strict=False)]
    return _authored(turns, LOW_SHA, content)


def _tool_round_no_content() -> dict[str, str]:
    return _authored(_tool_turns(("read_input", "read_tree"), [10, 26], "refused"), LOW_SHA, None)


def _tool_round_with_repair() -> dict[str, str]:
    asking = {"role": "assistant", "content": None, "reasoning_content": "think one", "tool_calls": _calls("read_input")}
    turns = [
        _authored_turn(1, 10, asking),
        _authored_turn(2, 300, {"role": "assistant", "content": "fixed reply"}),
        _authored_turn(3, 600, {"role": "assistant", "content": "done"}),
    ]
    content = [
        ({"role": "system", "content": SYSTEM}, 1),
        ({"role": "user", "content": "go"}, 1),
        ({"role": "assistant", "tool_calls": _calls("read_input")}, 2),
        ({"role": "tool", "tool_call_id": "call_1", "content": "file text"}, 2),
        ({"role": "assistant", "content": "bad"}, 3),
        ({"role": "user", "content": "fix it"}, 3),
    ]
    return _authored(turns, hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest(), content)


def _system_hash_mismatch() -> dict[str, str]:
    turns = [_authored_turn(1, 10, {"role": "assistant", "content": "hi"})]
    content = [({"role": "system", "content": SYSTEM}, 1), ({"role": "user", "content": "go"}, 1)]
    return _authored(turns, "f" * 64, content)


LITELLM_BUILDERS = {
    "single_call.json": _single_call,
    "anthropic_thinking.json": _anthropic_thinking,
    "fail_over_probe.json": _fail_over_probe,
    "deadline_cancelled.json": _deadline_cancelled,
    "repair_loss_markers.json": _repair_loss_markers,
    "aborted_transport.json": _aborted_transport,
    "partial_no_end.json": _partial_no_end,
    "local_container_run.json": _local_container_run,
    "tool_round_outcomes.json": _tool_round_outcomes,
    "tool_round_no_content.json": _tool_round_no_content,
    "tool_round_with_repair.json": _tool_round_with_repair,
    "system_hash_mismatch.json": _system_hash_mismatch,
}
