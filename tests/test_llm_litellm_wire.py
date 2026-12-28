"""Tests for scripts/llm/litellm_wire.py (the per-provider wire table).

A diff touching only requirements-dev.txt, requirements.txt or requirements-fast.txt selects this file, so a lock-only
bump runs these body-shape tests too (Decision 135 data edge).
"""

from __future__ import annotations

import dataclasses
import json
import os
from types import SimpleNamespace

import pytest

from scripts.llm import litellm_transport, litellm_wire
from scripts.llm.litellm_wire import TransportError, classify, read_response, read_secret, request_kwargs
from tests.fixtures import litellm_capture as cap

MESSAGES = [{"role": "user", "content": "hi"}]
NO_TOOLS = {"tools": None, "tool_choice": None, "response_format": None}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    cap.reset(monkeypatch)
    cap.set_keys(monkeypatch)


def _kwargs(sel, **over):
    args = {"api_key": "k", "max_tokens": 10, "timeout": 5.0, **NO_TOOLS, **over}
    return request_kwargs(sel, MESSAGES, **args)


class TestWireShapes:
    def test_primary_body(self) -> None:
        sel = cap.selection(role="primary")
        with cap.capture([cap.deepseek_body()]) as seen:
            litellm_transport.complete(cap.PERSONA, MESSAGES, max_tokens=10)
        body = seen.requests[0].body
        assert body["thinking"] == {"type": "enabled"}
        assert body["reasoning_effort"] == sel.effort
        assert "output_config" not in body
        assert body["model"] == sel.model.split("/", 1)[1]
        assert seen.requests[0].headers["authorization"] == "Bearer sentinel-value-1234"

    def test_fallback_body(self) -> None:
        sel = cap.selection(role="warm_fetched_escape_hatch")
        with cap.capture([cap.anthropic_body()]) as seen:
            litellm_transport.complete(cap.PERSONA, MESSAGES, max_tokens=2000, role="warm_fetched_escape_hatch")
        body = seen.requests[-1].body
        assert body["thinking"]["type"] == "adaptive"
        assert body["output_config"]["effort"] == sel.effort
        assert body["model"] == sel.model.split("/", 1)[1]
        assert seen.requests[-1].headers["x-api-key"] == "sentinel-value-1234"

    def test_request_kwargs_common(self) -> None:
        fmt = {"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "object"}}}
        tools = [{"type": "function", "function": {"name": "f"}}]
        out = _kwargs(cap.selection(role="primary"), tools=tools, tool_choice="auto", response_format=fmt)
        assert out["num_retries"] == 0
        assert "fallbacks" not in out and "_skip_mcp_handler" not in out
        assert out["tools"] == tools and out["tool_choice"] == "auto" and out["response_format"] == fmt
        assert _kwargs(cap.selection(role="primary"))["tool_choice"] is None

    def test_deepseek_disabled(self) -> None:
        sel = dataclasses.replace(cap.selection(role="primary"), thinking="disabled")
        out = _kwargs(sel)
        assert out["thinking"] == {"type": "disabled"} and "extra_body" not in out

    def test_other_prefix(self) -> None:
        base = cap.selection(role="primary")
        other = dataclasses.replace(base, model="other/some-model")
        assert _kwargs(other)["reasoning_effort"] == base.effort
        off = _kwargs(dataclasses.replace(other, thinking="disabled"))
        assert "reasoning_effort" not in off and "thinking" not in off

    def test_anthropic_refusals(self) -> None:
        sel = cap.selection(role="warm_fetched_escape_hatch")
        with pytest.raises(TransportError) as exc:
            _kwargs(dataclasses.replace(sel, thinking="disabled"))
        assert exc.value.kind == "refused" and exc.value.tag == "anthropic_thinking_always_on"
        for forced in ({"type": "function", "function": {"name": "f"}}, "required"):
            with pytest.raises(TransportError) as exc:
                _kwargs(sel, tool_choice=forced)
            assert exc.value.tag == "anthropic_thinking_forced_tool_choice"
        for ok in ("auto", "none", None):
            assert _kwargs(sel, tool_choice=ok)["reasoning_effort"] == sel.effort

    def test_read_secret(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("SOME_WIRE_VARIABLE", raising=False)
        with pytest.raises(TransportError) as exc:
            read_secret("SOME_WIRE_VARIABLE")
        assert exc.value.kind == "missing_credential" and "SOME_WIRE_VARIABLE" in str(exc.value)
        monkeypatch.setenv("SOME_WIRE_VARIABLE", "")
        with pytest.raises(TransportError):
            read_secret("SOME_WIRE_VARIABLE")
        monkeypatch.setenv("SOME_WIRE_VARIABLE", "value-x")
        assert read_secret("SOME_WIRE_VARIABLE") == "value-x"
        assert "value-x" not in str(exc.value)


def _response(model, usage, message, **extra):
    return SimpleNamespace(model=model, usage=usage, choices=[SimpleNamespace(message=message)], **extra)


class _Msg:
    def __init__(self, content, tool_calls=None, **fields):
        self.content = content
        self.tool_calls = tool_calls
        self._fields = {"role": "assistant", "content": content, "tool_calls": None, **fields}

    def model_dump(self):
        return dict(self._fields)


def _read(sel, response, **times):
    return read_response(response, selection=sel, persona="p", role=sel.role, attempt=2, latency_ms=7, **times)


def _usage(**fields):
    return litellm_wire.load_litellm().Usage(**fields)


class TestRecords:
    def test_deepseek_usage_and_served_model(self) -> None:
        sel = cap.selection(role="primary")
        usage = _usage(
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            prompt_cache_hit_tokens=30,
            prompt_cache_miss_tokens=70,
            prompt_tokens_details={"cached_tokens": 30},
            completion_tokens_details={"reasoning_tokens": 9},
        )
        call = SimpleNamespace(id="c1", type="function", function=SimpleNamespace(name="f", arguments="{}"))
        response = _response("dated-build", usage, _Msg("hello", [call], x=None, y=1), id="resp-9")
        content, calls, message, rec = _read(sel, response, started_at_ms=1000, responded_at_ms=1500)
        assert (content, message["y"]) == ("hello", 1) and "x" not in message
        assert calls == [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]
        assert rec.requested_model == sel.model and rec.model == "dated-build"
        assert (rec.tokens_input, rec.tokens_cache_read, rec.tokens_cache_creation) == (70, 30, 0)
        assert (rec.tokens_output, rec.reasoning_tokens, rec.attempt, rec.latency_ms) == (20, 9, 2, 7)
        assert (rec.response_id, rec.started_at_ms, rec.responded_at_ms, rec.usage_absent) == ("resp-9", 1000, 1500, ())
        assert rec.usage_raw["prompt_cache_hit_tokens"] == 30
        assert rec.cache_creation_1h_tokens is None and rec.cache_creation_5m_tokens is None

    def test_usage_raw_strips_none_recursively(self) -> None:
        sel = cap.selection(role="primary")
        usage = _usage(
            prompt_tokens=10,
            completion_tokens=3,
            total_tokens=13,
            prompt_cache_hit_tokens=0,
            prompt_cache_miss_tokens=10,
            prompt_tokens_details={"cached_tokens": 0},
        )
        rec = _read(sel, _response("m", usage, _Msg("x"), id="r"))[3]
        assert rec.usage_raw["prompt_tokens_details"] == {"cached_tokens": 0}
        assert "completion_tokens_details" not in rec.usage_raw

    def test_usage_raw_strips_none_inside_lists(self) -> None:
        sel = cap.selection(role="warm_fetched_escape_hatch")
        usage = _usage(
            prompt_tokens=10,
            completion_tokens=3,
            total_tokens=13,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
            iterations=[{"type": "message", "input_tokens": 10, "unused": None}, None],
        )
        rec = _read(sel, _response("m", usage, _Msg("x"), id="r"))[3]
        assert rec.usage_raw["iterations"] == [{"type": "message", "input_tokens": 10}]

    def test_deepseek_bare_usage_and_no_model(self) -> None:
        sel = cap.selection(role="primary")
        response = SimpleNamespace(choices=[SimpleNamespace(message=_Msg(None))])
        content, calls, _, rec = _read(sel, response)
        assert content == "" and calls == []
        assert rec.model is None and rec.reasoning_tokens is None
        assert rec.usage_raw is None
        assert (rec.tokens_input, rec.tokens_cache_read, rec.tokens_output) == (0, 0, 0)
        assert rec.usage_absent == ("tokens_cache_read", "tokens_input", "tokens_output")
        assert (rec.response_id, rec.started_at_ms, rec.responded_at_ms) == (None, None, None)

    def test_anthropic_records_have_no_reasoning_tokens(self) -> None:
        sel = cap.selection(role="warm_fetched_escape_hatch")
        usage = _usage(
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            cache_read_input_tokens=10,
            cache_creation_input_tokens=5,
            prompt_tokens_details={
                "cached_tokens": 10,
                "cache_creation_tokens": 5,
                "cache_creation_token_details": {"ephemeral_1h_input_tokens": 2, "ephemeral_5m_input_tokens": 3},
            },
            completion_tokens_details={"reasoning_tokens": 4},
        )
        rec = _read(sel, _response("m", usage, _Msg("x"), id="chatcmpl-local"))[3]
        assert rec.reasoning_tokens is None
        assert rec.response_id is None
        assert (rec.tokens_input, rec.tokens_cache_read, rec.tokens_cache_creation) == (85, 10, 5)
        assert (rec.cache_creation_1h_tokens, rec.cache_creation_5m_tokens) == (2, 3)

    def test_all_zero_usage_is_absent_and_tokens_come_from_map_usage(self) -> None:
        sel = cap.selection(role="warm_fetched_escape_hatch")
        usage = _usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
        rec = _read(sel, _response("m", usage, _Msg("x"), id="r"))[3]
        assert rec.usage_absent == ("tokens_cache_creation", "tokens_cache_read", "tokens_input", "tokens_output")
        assert "prompt_tokens -" not in open(litellm_wire.__file__, encoding="utf-8").read()


class _Status(Exception):
    def __init__(self, status, message=""):
        super().__init__(message)
        self.status_code = status


class TestClassify:
    @pytest.mark.parametrize(
        ("status", "message", "expected"),
        [
            (402, "", "credit_exhausted"),
            (400, "Your credit balance is too low to access", "credit_exhausted"),
            (401, "", "provider_error"),
            (404, "", "provider_error"),
            (400, "plain", "provider_error"),
            (408, "", "outage"),
            (429, "", "outage"),
            (500, "", "outage"),
            (503, "", "outage"),
            (529, "", "outage"),
            (None, "", "provider_error"),
        ],
    )
    def test_status_table(self, status, message, expected) -> None:
        assert classify(_Status(status, message)) == expected

    def test_exception_classes(self) -> None:
        litellm = litellm_wire.load_litellm()
        assert classify(litellm.Timeout("t", "m", "p")) == "outage"
        assert classify(litellm.UnsupportedParamsError("u", "p", "m")) == "provider_error"


class TestLoadLitellmOffline:
    def test_sets_both_local_variables_and_keeps_a_callers_value(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LITELLM_LOCAL_MODEL_COST_MAP", raising=False)
        monkeypatch.delenv("LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS", raising=False)
        litellm_wire.load_litellm()
        assert os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
        assert os.environ["LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS"] == "True"
        monkeypatch.setenv("LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS", "False")
        litellm_wire.load_litellm()
        assert os.environ["LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS"] == "False"


def _keys(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _keys(inner)


def test_anthropic_requests_mark_cache_breakpoints_and_deepseek_requests_do_not() -> None:
    """Asserts the top-level automatic cache field, not per-block markers."""
    with cap.capture([cap.anthropic_body()]) as seen:
        litellm_transport.complete(cap.PERSONA, MESSAGES, max_tokens=2000, role="warm_fetched_escape_hatch")
    assert seen.requests[-1].body["cache_control"] == {"type": "ephemeral"}
    with cap.capture([cap.deepseek_body()]) as seen:
        litellm_transport.complete(cap.PERSONA, MESSAGES, max_tokens=10)
    assert "cache_control" not in set(_keys(seen.requests[-1].body))
    other = dataclasses.replace(cap.selection(role="primary"), model="other/some-model")
    assert "cache_control" not in set(_keys(_kwargs(other)))


def _two_tool_calls(turn: int):
    status, body = cap.anthropic_body(text="looking", thinking=f"step {turn}", signature=f"sig-{turn}")
    for letter in ("a", "b"):
        body["content"].append(
            {"type": "tool_use", "id": f"toolu_{turn}{letter}", "name": "read_input", "input": {"name": letter}}
        )
    body["stop_reason"] = "tool_use"
    return status, body


def test_anthropic_turns_extend_an_unchanged_prefix() -> None:
    tools = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": f"{name} one blob",
                "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
            },
        }
        for name in ("read_input", "repo_read")
    ]
    messages = [{"role": "system", "content": "You review."}, {"role": "user", "content": "Review this."}]
    responses = [cap.anthropic_body(), _two_tool_calls(1), _two_tool_calls(2), cap.anthropic_body(text="{}")]
    with cap.capture(responses) as seen:
        for _ in range(3):
            result = litellm_transport.complete(
                cap.PERSONA,
                messages,
                max_tokens=2000,
                role="warm_fetched_escape_hatch",
                tools=tools,
                response_format={"type": "json_object"},
            )
            messages.append(result.message)
            messages.extend({"role": "tool", "tool_call_id": c["id"], "content": "text"} for c in result.tool_calls)
            messages.append({"role": "user", "content": "Two turns left."})
    turns = [r.body for r in seen.requests if "Reply with one word: OK" not in json.dumps(r.body["messages"])]
    assert len(turns) == 3
    for earlier, later in zip(turns, turns[1:]):
        for name in ("tools", "system", "thinking", "output_config"):
            assert json.dumps(earlier.get(name)) == json.dumps(later.get(name)), name
        assert len(later["messages"]) > len(earlier["messages"])
        assert json.dumps(later["messages"][: len(earlier["messages"])]) == json.dumps(earlier["messages"])
    assert [b["type"] for b in turns[-1]["messages"][1]["content"]] == ["thinking", "text", "tool_use", "tool_use"]
    assert turns[-1]["messages"][1]["content"][0]["signature"] == "sig-1"
    assert all(turns[0].get(name) for name in ("tools", "system", "thinking", "output_config"))
