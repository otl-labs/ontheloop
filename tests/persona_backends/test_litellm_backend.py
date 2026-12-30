import asyncio
import dataclasses
import json
import shutil
from contextlib import asynccontextmanager

import pytest
import yaml
from mcp.client import stdio as mcp_stdio

from src.persona_backends import RunAborted, RunRefused, mcp_bridge
from tests.persona_backends import fakes
from tests.persona_backends.fakes import ScriptedTransport as T
from tests.persona_backends.fakes import attempt, drive, error, final, tool

FB = "warm_fetched_escape_hatch"
READ = {"blob": "notes", "mode": "lines"}


def test_tool_then_final_succeeds_with_two_turn_events():
    t = T([tool(READ), final()])
    result, events = drive(t)
    assert result["outcome"] == "success"
    assert [e["kind"] for e in events if "kind" in e] == ["tool", "terminal_valid"]
    assert t.calls[1]["messages"][-2]["role"] == "assistant"
    assert t.calls[1]["messages"][-2]["reasoning_content"] == "thinking"
    assert t.calls[1]["messages"][-1]["role"] == "tool" and "1: line one" in t.calls[1]["messages"][-1]["content"]


def test_every_call_passes_json_object_and_read_input_tool():
    t = T([tool(READ), final()])
    drive(t)
    for call in t.calls:
        assert call["response_format"] == {"type": "json_object"}
        assert call["tools"][0]["function"]["name"] == "read_input"
        assert call["persona"] == "fixture_persona"


def test_invalid_then_valid_within_max_revisions():
    result, events = drive(T([final("nope"), final()]))
    assert result["outcome"] == "success" and events[-1]["revisions_used"] == 1


def test_revisions_exhausted_returns_schema_invalid():
    result, _ = drive(T([final("nope"), final("nope")]))
    assert result["failure"] == "schema_invalid"


def test_empty_output_is_a_repair_turn():
    t = T([error("empty_output", (attempt(outcome="empty_output"),)), final()])
    result, events = drive(t)
    assert result["outcome"] == "success"
    assert t.calls[1]["messages"][-1]["role"] == "user" and t.calls[1]["messages"][-2]["role"] == "user"
    assert events[1]["kind"] == "terminal_invalid"


def test_malformed_output_is_a_repair_turn():
    result, _ = drive(T([error("malformed_output", (attempt(outcome="malformed_output"),)), final()]))
    assert result["outcome"] == "success"


def test_max_turns_counts_retried_attempts():
    three = (attempt(outcome="outage", n=1), attempt(outcome="outage", n=2), attempt(n=3))
    result, events = drive(T([tool(READ, attempts=three), tool(READ, attempts=three), final()]))
    assert result["failure"] == "budget_exhausted" and events[-1]["turns_used"] == 6


def test_fail_over_attempts_stay_within_max_turns(tmp_path):
    for max_turns, over, expect_attempts in [(3, True, 1), (5, True, 2), (2, False, 2)]:
        t = T([final()])
        drive(t, contract=fakes.budget_contract(tmp_path / str(max_turns), max_turns))
        assert t.calls[0]["fail_over"] is over and t.calls[0]["max_attempts"] == expect_attempts


def test_fail_over_keeps_fallback_role():
    failed = dataclasses.replace(
        tool(READ), attempts=(attempt(outcome="outage"), attempt(outcome="outage", n=2), attempt(FB)), failed_over=True
    )
    t = T([failed, tool(READ), final()])
    result, _ = drive(t)
    assert result["outcome"] == "success"
    assert [c["role"] for c in t.calls] == ["primary", FB, FB]
    assert [c["fail_over"] for c in t.calls] == [True, False, False]


def test_fail_over_then_fallback_empty_output_counts_probe(tmp_path):

    root = tmp_path / "c"
    (root / "rendered").mkdir(parents=True)
    data = yaml.safe_load(fakes.FIXTURE.read_text(encoding="utf-8"))
    (root / "fixture_persona.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(fakes.FIXTURE.parent / "rendered" / "fixture_persona.txt", root / "rendered" / "fixture_persona.txt")
    attempts = (attempt(outcome="outage"), attempt(outcome="outage", n=2), attempt(FB, "empty_output"))
    t = T([error("empty_output", attempts), final()])
    result, events = drive(t, contract=root / "fixture_persona.yaml")
    assert result["outcome"] == "success"
    assert events[1]["probe_turn"] == 1 and events[-1]["turns_used"] == 5
    assert t.calls[1]["role"] == FB and t.calls[1]["max_attempts"] == 2 and t.calls[1]["fail_over"] is False


def test_deadline_returns_budget_exhausted():
    clock = fakes.FakeClock(step=100.0)
    t = T([tool(READ)])
    result, _ = drive(t, clock=clock)
    assert result["failure"] == "budget_exhausted" and "wall" in result["detail"] and not t.calls


def test_wait_for_timeout_returns_budget_exhausted(monkeypatch):
    async def slow(*_a, **_k):
        await asyncio.sleep(10)

    clock = fakes.FakeClock()
    real = asyncio.wait_for

    async def short(coro, _limit):
        return await real(coro, 0.01)

    monkeypatch.setattr(asyncio, "wait_for", short)
    result, events = drive(slow, clock=clock)
    assert result["failure"] == "budget_exhausted"
    assert events[1]["attempts_known"] is False and events[-1]["turns_used"] == 5


def test_input_incomplete_makes_no_call():
    t = T([])
    result, events = drive(t, {"change_id": "c1", "head_sha": fakes.SHA})
    assert result["failure"] == "input_incomplete" and not t.calls and len(events) == 2


def test_type_error_returns_input_unusable_when_listed(tmp_path):

    root = tmp_path / "c"
    (root / "rendered").mkdir(parents=True)
    data = yaml.safe_load(fakes.FIXTURE.read_text(encoding="utf-8"))
    data["failure_outputs"].append({"id": "input_unusable", "meaning": "x"})
    (root / "fixture_persona.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(fakes.FIXTURE.parent / "rendered" / "fixture_persona.txt", root / "rendered" / "fixture_persona.txt")
    t = T([])
    result, _ = drive(t, {**fakes.good_input(), "notes": 5}, contract=root / "fixture_persona.yaml")
    assert result["failure"] == "input_unusable" and not t.calls
    result, _ = drive(t, {**fakes.good_input(), "notes": 5})
    assert result["failure"] == "input_incomplete"


def test_fallback_unavailable_counts_upper_bound():
    t = T([error("fallback_unavailable")])
    with pytest.raises(RunAborted) as info:
        drive(t)
    events = info.value.events
    assert events[1]["attempts_known"] is False and events[-1]["turns_used"] == 5


def test_fallback_setup_refusal_counts_probe():
    attempts = (attempt(outcome="outage"), attempt(outcome="outage", n=2))
    t = T([error("refused", attempts)])
    with pytest.raises(RunAborted) as info:
        drive(t)
    assert info.value.kind == "refused"
    assert info.value.events[1]["probe_turn"] == 1 and info.value.events[-1]["turns_used"] == 3


def test_outage_raises_run_aborted_with_events():
    seen = []
    t = T([error("outage", (attempt(outcome="outage"),))])
    with pytest.raises(RunAborted) as info:
        drive(t, on_event=seen.append)
    assert info.value.kind == "outage"
    kinds = [(e.get("kind"), e.get("outcome")) for e in seen]
    assert ("transport_error", None) in kinds and (None, "aborted") in kinds
    assert seen[-1]["failure"] is None and seen[-1]["error"] == "outage"


def test_non_transport_exception_aborts():
    with pytest.raises(RunAborted) as info:
        drive(T([ValueError("boom")]))
    assert info.value.kind == "transport_exception" and "ValueError" in info.value.detail


def test_unknown_tool_gets_error_text():
    t = T([tool({}, name="other"), final()])
    drive(t)
    assert t.calls[1]["messages"][-1]["content"] == "error: unknown tool"


def test_facade_refuses_other_backends_and_workspace(tmp_path):
    with pytest.raises(RunRefused):
        drive(T([]), backend="claude_cli")
    with pytest.raises(RunRefused):
        drive(T([]), backend="codex_cli")
    with pytest.raises(RunRefused):
        drive(T([]), workspace=tmp_path)


def test_opening_message_lists_blobs():
    t = T([final()])
    drive(t)
    user = t.calls[0]["messages"][1]["content"]
    assert "notes: 3 lines" in user and "change_id: c1" in user
    assert json.dumps(t.calls[0]["messages"][0]["content"])


VERB = {"verb": "fake_rows"}


def test_warehouse_tool_turn_returns_server_text(tmp_path):
    t = T([tool({"limit": 1}, name="fake_rows"), final()])
    result, events = fakes.warehouse(tmp_path, t)
    assert result["outcome"] == "success"
    message = t.calls[1]["messages"][-1]
    assert message["role"] == "tool" and "synthetic row" in message["content"]
    turn = events[1]
    assert turn["tool_calls"] == ["fake_rows"] and turn["tool_result_bytes"] == [len(message["content"].encode())]
    assert events[-1]["turns_used"] == 2


def test_offered_tools_are_read_input_then_named_verbs(tmp_path):
    t = T([final()])
    fakes.warehouse(tmp_path, t)
    assert [spec["function"]["name"] for spec in t.calls[0]["tools"]] == ["read_input", "fake_rows"]


def test_contract_without_read_input_blob_offers_no_read_input_tool(tmp_path):
    t = T([final()])
    fakes.warehouse(tmp_path, t, contract=fakes.warehouse_contract(tmp_path, ("warehouse_read:fake_rows",)))
    assert [spec["function"]["name"] for spec in t.calls[0]["tools"]] == ["fake_rows"]
    assert "read_input" not in t.calls[0]["messages"][1]["content"] and "notes:" not in t.calls[0]["messages"][1]["content"]


def test_contract_naming_no_tools_sends_none(tmp_path):
    t = T([final()])
    drive(t, contract=fakes.warehouse_contract(tmp_path, ()))
    assert t.calls[0]["tools"] is None


def test_non_warehouse_run_starts_no_server():
    def boom():
        raise AssertionError("factory called")

    result, _ = drive(T([final()]), mcp_server=boom)
    assert result["outcome"] == "success"


def test_warehouse_without_server_is_refused(tmp_path):
    with pytest.raises(RunRefused, match="MCP server"):
        drive(T([final()]), contract=fakes.warehouse_contract(tmp_path))


def test_input_incomplete_starts_no_server(tmp_path):
    def boom():
        raise AssertionError("factory called")

    result, _ = drive(
        T([]), {"change_id": "c1", "head_sha": fakes.SHA}, contract=fakes.warehouse_contract(tmp_path), mcp_server=boom
    )
    assert result["failure"] == "input_incomplete"


def test_unavailable_server_aborts_before_any_call(tmp_path, monkeypatch):
    opened = fakes.recording_devnull(monkeypatch)
    t = T([])
    with pytest.raises(RunAborted) as info:
        fakes.warehouse(tmp_path, t, mode="crash")
    assert info.value.kind == "tool_server_unavailable" and not t.calls
    assert info.value.events[-1]["outcome"] == "aborted" and len(opened) == 1 and opened[0].closed


def test_factory_failure_aborts_unavailable(tmp_path, monkeypatch):
    opened = fakes.recording_devnull(monkeypatch)

    def factory():
        raise ImportError("no mcp")

    with pytest.raises(RunAborted) as info:
        drive(T([]), contract=fakes.warehouse_contract(tmp_path), mcp_server=factory)
    assert info.value.kind == "tool_server_unavailable" and info.value.detail == "ImportError"
    assert info.value.events[-1]["error"] == "tool_server_unavailable" and not opened


def test_errlog_devnull_closed_after_run(tmp_path, monkeypatch):
    opened = fakes.recording_devnull(monkeypatch)
    fakes.warehouse(tmp_path, [final()])
    assert len(opened) == 1 and opened[0].closed


def test_supplied_errlog_is_left_open(tmp_path):
    with (tmp_path / "err.txt").open("w", encoding="utf-8") as log:
        fakes.warehouse(tmp_path, [final()], mcp_errlog=log)
        assert not log.closed


def test_server_failure_mid_run_aborts(tmp_path):
    t = T([tool({}, name="fake_rows"), final()])
    with pytest.raises(RunAborted) as info:
        fakes.warehouse(tmp_path, t, mode="die")
    assert info.value.kind == "tool_server_error" and len(t.calls) == 1
    events = info.value.events
    assert events[1]["tool_calls"] == ["fake_rows"] and events[1]["tool_result_bytes"] == []
    assert events[-1]["outcome"] == "aborted" and events[-1]["turns_used"] == 1


def test_tool_turn_ended_at_is_transport_return(tmp_path, monkeypatch):
    now = [1000.0]

    def wall():
        return now[0]

    from src.persona_backends import mcp_bridge

    real = mcp_bridge.Bridge.call

    async def advancing(self, name, arguments_json):
        now[0] += 50.0
        return await real(self, name, arguments_json)

    monkeypatch.setattr(mcp_bridge.Bridge, "call", advancing)
    _, events = fakes.warehouse(tmp_path, [tool({}, name="fake_rows"), final()], wall=wall)
    assert events[1]["ended_at_ms"] == 1000000 and events[-1]["ended_at_ms"] == 1050000


def test_startup_hang_returns_budget_exhausted(tmp_path):
    t = T([final()])
    result, events = fakes.warehouse(tmp_path, t, mode="hang", contract=fakes.warehouse_contract(tmp_path, seconds=1))
    assert result["failure"] == "budget_exhausted" and "started" in result["detail"] and not t.calls
    assert events[-1]["outcome"] == "failure"


def test_warehouse_call_past_deadline_returns_budget_exhausted(tmp_path, monkeypatch):
    real = asyncio.wait_for

    async def short(coro, limit):
        return await real(coro, 0.01 if limit < 3000 else limit)

    monkeypatch.setattr(asyncio, "wait_for", short)
    t = T([tool({}, name="fake_rows"), final()])
    result, events = fakes.warehouse(tmp_path, t, mode="slow", contract=fakes.warehouse_contract(tmp_path, seconds=2000))
    assert result["failure"] == "budget_exhausted" and "started" not in result["detail"] and len(t.calls) == 1
    assert events[1]["tool_calls"] == ["fake_rows"] and events[-1]["outcome"] == "failure"


def test_transport_outage_with_bridge_open_aborts(tmp_path):
    t = T([error("outage", (attempt(outcome="outage"),))])
    with pytest.raises(RunAborted) as info:
        fakes.warehouse(tmp_path, t)
    assert type(info.value) is RunAborted and info.value.kind == "outage"


def test_unlisted_tool_name_with_bridge_open_gets_error_text(tmp_path):
    t = T([tool({}, name="fake_by_ids"), final()])
    fakes.warehouse(tmp_path, t)
    assert t.calls[1]["messages"][-1]["content"] == "error: unknown tool"


def test_fail_over_turn_carries_probe_record():
    probe = fakes.record(FB)
    failed = dataclasses.replace(
        final(),
        attempts=(attempt(outcome="outage"), attempt(outcome="outage", n=2), attempt(FB)),
        failed_over=True,
        probe_record=probe,
    )
    _, events = drive(T([failed]))
    assert events[1]["probe_record"] == dataclasses.asdict(probe) and events[1]["failed_over"] is True
    _, events = drive(T([error("empty_output", (attempt(FB, "empty_output"),), probe), final()]))
    assert events[1]["probe_record"] == dataclasses.asdict(probe)


def test_header_tools_sha256_matches_tools_sent():
    from src.persona_backends import events as ev

    t = T([final()])
    _, events = drive(t)
    assert events[0]["tools_sha256"] == ev.tools_sha256(t.calls[0]["tools"])


def test_header_tools_sha256_covers_bridge_specs(tmp_path):
    from src.persona_backends import events as ev

    seen = []
    t = T([final()])
    _, events = fakes.warehouse(tmp_path, t, on_event=seen.append)
    assert events[0]["tools_sha256"] == ev.tools_sha256(t.calls[0]["tools"])
    heads = [e for e in seen if "schema" in e]
    assert len(heads) == 1 and heads[0] is events[0] and seen == events


def test_first_written_header_is_final(tmp_path):
    seen = []
    _, events = fakes.warehouse(tmp_path, [final()], on_event=seen.append)
    assert seen[0] is events[0] and "schema" in seen[0] and sum("schema" in e for e in seen) == 1
    assert seen[0]["schema"] == 2 and seen[0]["tools_sha256"] is not None


def _head_then_end(events):
    assert ["schema" in e for e in events[:1]] == [True] and "outcome" in events[-1] and len(events) == 2


def test_early_exits_write_header_then_end(tmp_path):
    result, events = drive(T([]), {"change_id": "c1", "head_sha": fakes.SHA})
    assert result["failure"] == "input_incomplete"
    _head_then_end(events)

    def factory():
        raise ImportError("no mcp")

    with pytest.raises(RunAborted) as info:
        drive(T([]), contract=fakes.warehouse_contract(tmp_path), mcp_server=factory)
    _head_then_end(info.value.events)
    _, events = fakes.warehouse(tmp_path, [final()], mode="hang", contract=fakes.warehouse_contract(tmp_path, seconds=1))
    _head_then_end(events)


def _fill_cut(monkeypatch, *, finish_first=False):
    real = asyncio.wait_for

    async def short(coro, _limit):
        if finish_first:
            await coro
            raise asyncio.TimeoutError
        return await real(coro, 0.01)

    monkeypatch.setattr(asyncio, "wait_for", short)


def _cut_turn(script, monkeypatch, **kw):
    _fill_cut(monkeypatch, **kw)
    result, events = drive(fakes.CapturingTransport(script), clock=fakes.FakeClock())
    assert result["failure"] == "budget_exhausted"
    turns = [e for e in events if "turn" in e]
    return turns[0], events[-1], events


def _flight(role="primary", n=3):
    return dataclasses.replace(attempt(role, "cancelled", n), latency_ms=0)


def test_deadline_mid_call_records_cancelled_in_flight(monkeypatch):
    fill = fakes.Fill((attempt(outcome="outage"), attempt(outcome="outage", n=2)), _flight())
    turn, end, _ = _cut_turn([fill], monkeypatch)
    assert [(a["attempt"], a["outcome"]) for a in turn["attempts"]] == [(1, "outage"), (2, "outage"), (3, "cancelled")]
    last = turn["attempts"][-1]
    assert (last["provider"], last["billing_shape"], last["started_at_ms"]) == ("p", "b", 1000) and last["latency_ms"] >= 0
    assert turn["attempts_known"] is True and turn["role"] == "primary" and turn["failed_over"] is False
    assert end["turns_used"] == 3 and turn["probe_turn"] == 0


def test_deadline_in_backoff_adds_no_entry(monkeypatch):
    turn, end, _ = _cut_turn([fakes.Fill((attempt(outcome="outage"),))], monkeypatch)
    assert [a["outcome"] for a in turn["attempts"]] == ["outage"] and end["turns_used"] == 1


def test_deadline_after_asserted_probe_keeps_probe_record(monkeypatch):
    probe = fakes.record(FB)
    fill = fakes.Fill((attempt(outcome="outage"), attempt(outcome="outage", n=2)), _flight(FB, 1), None, probe)
    turn, end, _ = _cut_turn([fill], monkeypatch)
    assert turn["probe_record"] == dataclasses.asdict(probe) and turn["probe_turn"] == 1
    assert turn["attempts"][-1]["outcome"] == "cancelled" and turn["attempts"][-1]["role"] == FB
    assert turn["role"] == FB and turn["failed_over"] is True and end["turns_used"] == 4


def test_deadline_during_probe_records_cancelled_probe_entry(monkeypatch):
    fill = fakes.Fill((attempt(outcome="outage"), attempt(outcome="outage", n=2)), _flight(FB, 0))
    turn, end, _ = _cut_turn([fill], monkeypatch)
    last = turn["attempts"][-1]
    assert (last["role"], last["attempt"], last["outcome"]) == (FB, 0, "cancelled")
    assert turn["role"] == "primary" and turn["failed_over"] is False and turn["probe_turn"] == 0
    assert end["turns_used"] == 3


def test_deadline_on_fallback_turn_keeps_starting_role(monkeypatch):
    failed = dataclasses.replace(
        tool(READ), attempts=(attempt(outcome="outage"), attempt(outcome="outage", n=2), attempt(FB)), failed_over=True
    )
    _fill_cut(monkeypatch)
    _, events = drive(fakes.CapturingTransport([failed, fakes.Fill((), _flight(FB, 1))]), clock=fakes.FakeClock())
    turn = [e for e in events if "turn" in e][-1]
    assert turn["role"] == FB and turn["failed_over"] is False and turn["probe_turn"] == 0
    assert turn["attempts"][-1]["outcome"] == "cancelled"


def test_deadline_after_returned_call_keeps_its_record(monkeypatch):
    done = fakes.Fill((attempt(),), None, fakes.record(), None, final())
    turn, _, _ = _cut_turn([done], monkeypatch, finish_first=True)
    assert [a["outcome"] for a in turn["attempts"]] == ["ok"] and turn["record"] == dataclasses.asdict(fakes.record())


def test_deadline_with_unfilled_capture_keeps_unknown(monkeypatch):
    async def blind(*_a, **_k):
        await asyncio.sleep(10)

    _fill_cut(monkeypatch)
    _, events = drive(blind, clock=fakes.FakeClock())
    turn = [e for e in events if "turn" in e][0]
    assert turn["attempts"] == [] and turn["attempts_known"] is False and events[-1]["turns_used"] == 5


def test_fallback_unavailable_lands_primary_and_probe_attempts():
    probe = attempt(FB, "outage", 0)
    t = T([error("fallback_unavailable", (attempt(outcome="outage"), attempt(outcome="outage", n=2), probe))])
    with pytest.raises(RunAborted) as info:
        drive(t)
    turn = [e for e in info.value.events if "turn" in e][0]
    assert [a["attempt"] for a in turn["attempts"]] == [1, 2, 0] and turn["attempts_known"] is True
    assert turn["role"] == "primary" and turn["failed_over"] is False and turn["probe_turn"] == 0
    assert info.value.events[-1]["turns_used"] == 3


SENTINEL = "sentinel-secret-text"


def _inject(monkeypatch, make):
    fired = []

    @asynccontextmanager
    async def wrapped(*args, **kwargs):
        try:
            async with mcp_stdio.stdio_client(*args, **kwargs) as streams:
                yield streams
        finally:
            fired.append(True)
            raise make()

    monkeypatch.setattr(mcp_bridge, "stdio_client", wrapped)
    return fired


@pytest.mark.parametrize("make", [lambda: OSError(SENTINEL), lambda: ExceptionGroup(SENTINEL, [OSError(SENTINEL)])])
@pytest.mark.parametrize(("script", "outcome"), [([final()], "success"), ([final("nope"), final("nope")], "failure")])
def test_bridge_teardown_error_after_end_keeps_one_end_record(tmp_path, monkeypatch, capsys, make, script, outcome):
    fired = _inject(monkeypatch, make)
    seen = []
    result, events = fakes.warehouse(tmp_path, script, on_event=seen.append)
    ends = [e for e in events if "outcome" in e and "turns_used" in e]
    assert fired and result["outcome"] == outcome
    assert len(ends) == 1 and ends[0]["outcome"] == outcome
    assert len([e for e in seen if "turns_used" in e]) == 1
    err = capsys.readouterr().err
    assert err.count("bridge teardown failed after the run ended: the server failed during shutdown") == 1
    assert SENTINEL not in err


@pytest.mark.parametrize("make", [lambda: RuntimeError(SENTINEL), lambda: ExceptionGroup("g", [RuntimeError(SENTINEL)])])
def test_bridge_teardown_unexpected_error_after_end_propagates(tmp_path, monkeypatch, make):
    fired = _inject(monkeypatch, make)
    seen = []
    with pytest.raises((RuntimeError, ExceptionGroup)) as info:
        fakes.warehouse(tmp_path, [final()], on_event=seen.append)
    assert fired and not isinstance(info.value, RunAborted)
    ends = [e for e in seen if "turns_used" in e]
    assert len(ends) == 1 and ends[0]["outcome"] == "success"


def test_bridge_teardown_error_after_abort_keeps_one_aborted_end(tmp_path, monkeypatch):
    fired = _inject(monkeypatch, lambda: OSError(SENTINEL))
    t = T([error("outage", (attempt(outcome="outage"),))])
    with pytest.raises(RunAborted) as info:
        fakes.warehouse(tmp_path, t)
    ends = [e for e in info.value.events if "turns_used" in e]
    assert fired and info.value.kind == "outage" and len(ends) == 1 and ends[0]["outcome"] == "aborted"


def test_bridge_teardown_cancellation_after_end_propagates(tmp_path, monkeypatch):
    fired = _inject(monkeypatch, asyncio.CancelledError)
    seen = []
    with pytest.raises(asyncio.CancelledError):
        fakes.warehouse(tmp_path, [final()], on_event=seen.append)
    assert fired and len([e for e in seen if "turns_used" in e]) == 1


def test_role_input_starts_on_that_role_without_fail_over():
    for role in (FB, "primary"):
        t = T([final(attempts=(attempt(role),))])
        _, events = drive(t, role=role)
        turn = [e for e in events if "turn" in e][0]
        assert (t.calls[0]["role"], t.calls[0]["fail_over"]) == (role, False)
        assert (turn["role"], turn["failed_over"]) == (role, False)
    t = T([error("outage", (attempt(outcome="outage"),) * 3)])
    with pytest.raises(RunAborted):
        drive(t, role="primary")
    assert len(t.calls) == 1 and t.calls[0]["fail_over"] is False and t.calls[0]["role"] == "primary"
    t = T([final()])
    drive(t)
    assert t.calls[0]["fail_over"] is True


def test_role_input_refusal_reservation_and_probe_turn(tmp_path, monkeypatch):
    for bad in ("other", ""):
        t = T([])
        with pytest.raises(RunRefused, match="primary.*warm_fetched_escape_hatch"):
            drive(t, role=bad)
        assert not t.calls
    t = T([])
    result, _ = drive(t, contract=fakes.budget_contract(tmp_path, 1), role=FB)
    assert result["failure"] == "budget_exhausted" and "fallback probe" in result["detail"] and not t.calls
    probe = fakes.record(FB)
    t = T([error("empty_output", (attempt(FB, "empty_output"),), probe), final(attempts=(attempt(FB),), probe_record=probe)])
    result, events = drive(t, contract=fakes.budget_contract(tmp_path, 5), role=FB)
    turns = [e for e in events if "turn" in e]
    assert t.calls[0]["max_attempts"] == min(3, 5 - 1) == 3 and t.calls[1]["max_attempts"] == 3
    assert [(x["probe_turn"], x["failed_over"]) for x in turns] == [(1, False), (1, False)]
    assert events[-1]["turns_used"] == 4
    _fill_cut(monkeypatch)
    cut = fakes.Fill((attempt(FB, "outage"),), None, None, probe)
    _, events = drive(fakes.CapturingTransport([cut]), role=FB, clock=fakes.FakeClock())
    assert [e["probe_turn"] for e in events if "turn" in e] == [1]


def test_read_tree_refusal_dispatch_and_cap(tmp_path):
    kw = fakes.rt_kwargs(tmp_path)
    with pytest.raises(RunRefused, match="needs a mounted tree"):
        drive(T([final()]), contract=kw["contract"])
    assert drive(T([fakes.RT_LIST] * 2 + [final()]), **kw)[0]["failure"] == "review_incomplete"


def test_on_message_sink_is_called_before_each_transport_call():
    seen: list[tuple[int, int, str]] = []
    t = T([tool(READ), final()])
    drive(t, on_message=lambda m, n, r: seen.append((len(t.calls), n, m["role"])))
    assert seen == [(0, 1, "system"), (0, 1, "user"), (1, 2, "assistant"), (1, 2, "tool")]


def _wrap_run(tmp_path, script, **kw):
    t = T(script)
    result, events = drive(t, contract=fakes.wrap_contract(tmp_path), **kw)
    return t, result, events


def test_wrap_up_notice_and_refusals_reach_on_message(tmp_path):
    seen: list[tuple[str, str]] = []
    sink = lambda m, n, r: seen.append((m["role"], str(m["content"])))  # noqa: E731
    t, result, events = _wrap_run(tmp_path, [tool(READ)] * 8 + [final()], on_message=sink)
    assert result["outcome"] == "success"
    users = [m["content"] for m in t.calls[-1]["messages"] if m["role"] == "user"]
    notices = [u for u in users if u.startswith("Runtime notice")]
    assert len(notices) == 2 and "4 of 10" in notices[0] and "2 of 10" in notices[1]
    tools = [m["content"] for m in t.calls[-1]["messages"] if m["role"] == "tool"]
    assert sum(c.startswith("refused:") for c in tools) == 1
    assert [c for r, c in seen if r == "user" and c.startswith("Runtime notice")] == notices
    assert events[-1]["wrap_up"] == {
        "notice_turn": 6,
        "turns_used_at_notice": 6,
        "tool_calls_refused": 1,
        "result_after_notice": True,
    }


def test_wrap_up_marker_counts_refusals_of_a_budget_exhausted_end(tmp_path):
    _, result, events = _wrap_run(tmp_path, [tool(READ)] * 10)
    assert result["failure"] == "budget_exhausted"
    assert events[-1]["wrap_up"]["tool_calls_refused"] == 3 and events[-1]["wrap_up"]["result_after_notice"] is False


def test_contract_without_wrap_up_sends_no_notice_and_no_marker():
    t = T([tool(READ)] * 5 + [final()])
    _, events = drive(t)
    assert "wrap_up" not in events[-1]
    assert not any(m["role"] == "user" and "Runtime notice" in m["content"] for m in t.calls[-1]["messages"])


def test_a_whole_reads_contract_holds_a_result_until_the_blob_is_read(tmp_path):
    data = yaml.safe_load(fakes.FIXTURE.read_text(encoding="utf-8"))
    data["budget"]["whole_reads"] = [{"blob": "notes", "headings": ["## "], "verdicts": ["PROCEED"]}]
    data["failure_outputs"].append({"id": "changes_unread", "meaning": "A result came before every line was read."})
    shutil.copytree(fakes.PROMPT.parent, tmp_path / "rendered")
    (tmp_path / "fixture_persona.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    script = [tool({"blob": "notes", "mode": "lines", "end": 1}), final(), final()]
    result, _ = drive(T(script), contract=tmp_path / "fixture_persona.yaml")
    assert result["failure"] == "changes_unread"
