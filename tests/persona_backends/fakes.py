"""Scripted fake transport and fake clocks keeping the real transport's shapes."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import shutil
from pathlib import Path
from typing import Any

import yaml

from scripts.llm.litellm_transport import TransportResult
from scripts.llm.litellm_wire import Attempt, CallRecord, TransportError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "persona_backends" / "fixture_persona.yaml"
PROMPT = FIXTURE.parent / "rendered" / "fixture_persona.txt"
SHA = "a" * 40
VALID = json.dumps({"outcome": "success", "verdict": "PROCEED", "findings": []})


FIELD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["outcome", "verdict", "findings"],
    "properties": {
        "outcome": {"const": "success"},
        "verdict": {"type": "string", "enum": ["PROCEED", "REVISE"]},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity"],
                "properties": {"severity": {"type": "string", "enum": ["blocking", "nit"]}},
            },
        },
    },
}
RULE: dict[str, Any] = {
    "cases": [{"verdict": "REVISE", "any": [{"array": "findings", "field": "severity", "in": ["blocking"]}]}],
    "otherwise": "PROCEED",
}


def rule_contract(tmp_path: Path, rule: Any, output_schema: dict[str, Any] | None = None) -> Path:
    import yaml

    root = tmp_path / "rule"
    (root / "rendered").mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    data["verdict_consistency"] = rule
    if output_schema is not None:
        data["output_schema"] = output_schema
    contract = root / "fixture_persona.yaml"
    contract.write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(PROMPT, root / "rendered" / "fixture_persona.txt")
    return contract


def budget_contract(tmp_path: Path, max_turns: int) -> Path:
    import yaml

    root = tmp_path / "budget"
    (root / "rendered").mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    data["budget"]["max_turns"] = max_turns
    contract = root / "fixture_persona.yaml"
    contract.write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(PROMPT, root / "rendered" / "fixture_persona.txt")
    return contract


def rt_contract(tmp_path: Path, trees: tuple[str, ...] = ("head",), budget: dict[str, int] | None = None) -> Path:
    import yaml

    root = tmp_path / "rt"
    (root / "rendered").mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    data["capabilities"] += [f"read_tree:{t}" for t in trees]
    limits = {"max_calls": 2, "max_read_bytes": 1000, "max_search_results": 5, "max_total_bytes": 100000}
    data["budget"]["read_tree"] = budget or limits
    data["failure_outputs"].append({"id": "review_incomplete", "meaning": "A read limit was reached."})
    path = root / "fixture_persona.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(PROMPT, root / "rendered" / "fixture_persona.txt")
    return path


def rt_trees(tmp_path: Path) -> dict[str, Path]:
    head = tmp_path / "head"
    head.mkdir(exist_ok=True)
    (head / "a.txt").write_text("alpha\nbeta needle\n", encoding="utf-8")
    return {"head": head}


def rt_kwargs(tmp_path: Path, max_calls: int = 1) -> dict[str, Any]:
    budget = {"max_calls": max_calls, "max_read_bytes": 1000, "max_search_results": 5, "max_total_bytes": 100000}
    return {"contract": rt_contract(tmp_path, budget=budget), "trees": rt_trees(tmp_path)}


def good_input(notes: str = "line one\nline two\nline three") -> dict[str, Any]:
    return {"change_id": "c1", "head_sha": SHA, "notes": notes}


def attempt(role: str = "primary", outcome: str = "ok", n: int = 1) -> Attempt:
    return Attempt(role, "m/x", n, outcome, 5, "p", "b", 1000)


def record(role: str = "primary") -> CallRecord:
    return CallRecord(
        "fixture_persona",
        role,
        "p",
        "m/x",
        "m/x",
        "b",
        "enabled",
        "high",
        10,
        5,
        0,
        0,
        None,
        1,
        5,
        response_id="resp-1",
        usage_raw={"prompt_tokens": 10, "completion_tokens": 5},
        started_at_ms=1000,
        responded_at_ms=1005,
    )


def final(
    content: str = VALID,
    *,
    attempts: tuple[Attempt, ...] | None = None,
    failed_over: bool = False,
    finish="stop",
    probe_record: CallRecord | None = None,
):
    message = {"role": "assistant", "content": content}
    return TransportResult(content, [], message, finish, record(), attempts or (attempt(),), failed_over, probe_record)


def tool(arguments: dict[str, Any] | str, name: str = "read_input", *, attempts: tuple[Attempt, ...] | None = None):
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    call = {"id": "call_1", "type": "function", "function": {"name": name, "arguments": raw}}
    message = {"role": "assistant", "content": "", "tool_calls": [call], "reasoning_content": "thinking"}
    return TransportResult("", [call], message, "tool_calls", record(), attempts or (attempt(),), False)


def error(kind: str, attempts: tuple[Attempt, ...] = (), probe_record: CallRecord | None = None) -> TransportError:
    failure = TransportError(kind, f"fake {kind}", attempts=attempts)
    failure.probe_record = probe_record
    return failure


class ScriptedTransport:
    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, persona: str, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        self.calls.append({"persona": persona, "messages": messages, **kwargs})
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


@dataclasses.dataclass
class Fill:
    """One scripted call that fills its capture, then returns result or, with none, waits forever."""

    attempts: tuple[Attempt, ...] = ()
    in_flight: Attempt | None = None
    record: CallRecord | None = None
    probe_record: CallRecord | None = None
    result: Any = None


class CapturingTransport(ScriptedTransport):
    async def __call__(self, persona: str, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        item = self.script[0]
        if not isinstance(item, Fill):
            return await super().__call__(persona, messages, **kwargs)
        self.script.pop(0)
        self.calls.append({"persona": persona, "messages": messages, **kwargs})
        capture = kwargs["capture"]
        capture.filled = True
        capture.attempts.extend(item.attempts)
        capture.in_flight, capture.record, capture.probe_record = item.in_flight, item.record, item.probe_record
        if item.result is not None:
            return item.result
        await asyncio.Event().wait()
        return None


class FakeClock:
    def __init__(self, step: float = 0.0) -> None:
        self.now = 1000.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def drive(transport, materialised=None, *, contract=FIXTURE, workspace=None, backend="litellm", **kwargs):
    import asyncio

    from src.persona_backends import run_persona

    return asyncio.run(
        run_persona(
            contract, good_input() if materialised is None else materialised, workspace, backend, transport=transport, **kwargs
        )
    )


RT_LIST = tool({"tree": "head", "op": "list"}, name="read_tree")


ROOT = Path(__file__).resolve().parents[2]


def warehouse_contract(tmp_path, capabilities=("read_input:notes", "warehouse_read:fake_rows"), seconds=None):
    root = tmp_path / "w"
    (root / "rendered").mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    data["capabilities"] = list(capabilities)
    if seconds is not None:
        data["budget"]["max_wall_clock_seconds"] = seconds
    (root / "fixture_persona.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(FIXTURE.parent / "rendered" / "fixture_persona.txt", root / "rendered" / "fixture_persona.txt")
    return root / "fixture_persona.yaml"


def mcp_server(mode="ok", env=None):
    import sys

    from mcp.client.stdio import StdioServerParameters

    def factory():
        return StdioServerParameters(
            command=sys.executable, args=["-m", "tests.persona_backends.fake_mcp_server", mode], cwd=ROOT, env=env
        )

    return factory


def warehouse(tmp_path, script, mode="ok", contract=None, **kw):
    return drive(
        ScriptedTransport(script) if isinstance(script, list) else script,
        contract=contract or warehouse_contract(tmp_path),
        mcp_server=mcp_server(mode),
        **kw,
    )


def recording_devnull(monkeypatch):
    opened = []
    import os

    real = os.devnull

    def helper():
        handle = open(real, "w", encoding="utf-8")
        opened.append(handle)
        return handle

    monkeypatch.setattr("src.persona_backends.litellm_backend._open_devnull", helper)
    return opened


def wrap_contract(tmp_path: Path, max_turns: int = 10, notice: int = 4, stop: int = 2) -> Path:
    import yaml

    root = tmp_path / "wrap"
    (root / "rendered").mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    data["budget"]["max_turns"] = max_turns
    data["budget"]["wrap_up"] = {"notice_turns_left": notice, "stop_tools_turns_left": stop}
    contract = root / "fixture_persona.yaml"
    contract.write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(PROMPT, root / "rendered" / "fixture_persona.txt")
    return contract
