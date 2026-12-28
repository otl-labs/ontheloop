"""The litellm transcript mapper (rec-6082): rules LT-1..LT-7 over hand-built events and content.jsonl written by the real
ContentLog (rec-6083), plus the producer seam's refs."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

import pytest

from src.persona_backends import events as ev
from src.turn_capture import litellm_producer as lp
from src.turn_capture import litellm_transcripts as lt
from tests.fixtures.turn_capture_litellm_cases import HOST_RUN, T0, call, rec

PIN = T0 * 1000
HOST = HOST_RUN.encode()
SYSTEM = "You are the persona."
SYSTEM_SHA = hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest()
ARGS = '{"mode": "lines", "blob": "notes"}'
CANON = '{"blob":"notes","mode":"lines"}'


def _turn(n=1, *, message=None, attempts=None, record="default", probe=None, known=True, at=10):
    attempt = dataclasses.replace(call(at=at), outcome="ok")
    return ev.turn_record(
        turn=n,
        role="primary",
        attempts=[ev.attempt_dict(attempt)] if attempts is None else attempts,
        attempts_known=known,
        probe_turn=0,
        record=dataclasses.asdict(rec(n=n, at=at)) if record == "default" else record,
        failed_over=False,
        finish_reason="stop",
        tool_calls=[],
        tool_result_bytes=[],
        kind="terminal_valid",
        revision=0,
        message=message,
        started_at_ms=PIN + at,
        ended_at_ms=PIN + at + 100,
        probe_record=probe,
    )


def _events(turns, sha=SYSTEM_SHA):
    head = ev.header("c.yaml", "fixture_persona", 3, sha, "e" * 64, PIN)
    return {"header": head, "turns": turns, "end": ev.end_record("success", None, len(turns), 0, PIN + 900)}


def _log(tmp_path: Path, lines) -> str:
    log = ev.ContentLog(tmp_path / "content.jsonl")
    for message, turn in lines:
        log.append(message, turn, 0)
    log.close()
    return log.path.read_text(encoding="utf-8")


def _tool_call(arguments=ARGS):
    return {"id": "call_1", "type": "function", "function": {"name": "read_input", "arguments": arguments}}


def _round(tmp_path):
    """Two turns: a tool-calling reply with thinking, then a final reply; the log holds what each call sent."""
    first = {
        "role": "assistant",
        "content": None,
        "reasoning_content": "think one",
        "tool_calls": [_tool_call()],
    }
    final = {"role": "assistant", "content": "done"}
    events = _events([_turn(1, message=first, at=10), _turn(2, message=final, at=300)])
    content = _log(
        tmp_path,
        [
            ({"role": "system", "content": SYSTEM}, 1),
            ({"role": "user", "content": "go"}, 1),
            ({"role": "assistant", "tool_calls": [_tool_call()]}, 2),
            ({"role": "tool", "tool_call_id": "call_1", "content": "file text"}, 2),
        ],
    )
    return events, content


def _map(events, content, host=HOST) -> lt.Transcripts:
    done = lt.map_transcripts(events, host, content)
    assert isinstance(done, lt.Transcripts)
    return done


def _by(done: lt.Transcripts) -> list[tuple[str, str, str, str]]:
    return [(r["purpose"], r["origin"], r.get("content", ""), r["observation_ref"]) for r in done.rows]


def test_each_turn_emits_thinking_response_and_tool_input_rows(tmp_path):
    events, content = _round(tmp_path)
    done = _map(events, content)
    calls = lp.call_refs(events, HOST)
    assert isinstance(calls, lp.CallRefs)
    one, two = (calls.turns[n].success["entity_ref"] for n in (1, 2))
    assert _by(done) == [
        ("system", "harness", SYSTEM, one),
        ("prompt", "harness", "go", one),
        ("thinking", "agent", "think one", one),
        ("tool_input", "agent", CANON, one),
        ("tool_result", "tool", "file text", f"{calls.session}/call/1/tool/0"),
        ("response", "agent", "done", two),
    ]
    assert dict(done.diagnostics) == {"content_assistant_lines": 1}
    refs = [r["external_ref"] for r in done.rows]
    assert refs[2:4] == [f"{one}#0", f"{one}#1"] and refs[5] == f"{two}#0"
    assert refs[0] == f"{calls.session}/content/1" and refs[4] == f"{calls.session}/content/4"
    assert len(set(refs)) == len(refs)


def test_rows_carry_the_hung_on_call_columns_and_are_scrubbed_hashed(tmp_path):
    events, content = _round(tmp_path)
    done = _map(events, content)
    calls = lp.call_refs(events, HOST)
    for row in done.rows:
        turn = 2 if row["purpose"] in {"tool_result", "response"} else 1
        call_row = calls.turns[turn].success
        assert row["source_ordinal"] == call_row["source_ordinal"]
        assert row["event_timestamp"] == call_row["event_timestamp"]
        assert row["model"] == call_row["model"] and row["event_kind"] == "point"
        assert (row["producer"], row["producer_version"], row["parser_version"]) == ("litellm", "litellm-3", 3)
        assert row["content_sha256"] == hashlib.sha256(row["content"].encode("utf-8")).hexdigest()
        assert row["content_bytes"] == len(row["content"].encode("utf-8")) and "content_omitted_reason" not in row
    ordinals = [r["source_ordinal"] for r in done.rows]
    assert ordinals == sorted(ordinals)


def test_secrets_are_scrubbed_before_hashing(tmp_path):
    leaked = "AKIA" + "IOSFODNN7EXAMPLE"
    message = {"role": "assistant", "content": f"key {leaked}"}
    done = _map(_events([_turn(1, message=message)]), None)
    (row,) = done.rows
    assert leaked not in row["content"] and "[REDACTED:" in row["content"]
    assert row["content_sha256"] == hashlib.sha256(row["content"].encode("utf-8")).hexdigest()


def test_content_absent_is_typed_and_assistant_rows_remain():
    done = _map(_events([_turn(1, message={"role": "assistant", "content": "hi"})]), None)
    assert [r["purpose"] for r in done.rows] == ["response"] and dict(done.diagnostics) == {"content_absent": 1}


def test_system_hash_gate(tmp_path):
    events, content = _round(tmp_path)
    events["header"]["rendered_prompt_sha256"] = "0" * 64
    done = _map(events, content)
    assert "system" not in [r["purpose"] for r in done.rows] and done.diagnostics["system_hash_mismatch"] == 1


def test_lone_surrogate_system_is_a_hash_mismatch():
    content = json.dumps({"seq": 1, "turn": 1, "revision": 0, "message": {"role": "system", "content": "\ud800"}}) + "\n"
    done = _map(_events([_turn(1)]), content)
    assert done.rows == [] and done.diagnostics["system_hash_mismatch"] == 1


def test_repair_user_line_is_a_system_row(tmp_path):
    events = _events([_turn(1, message={"role": "assistant", "content": "a"}), _turn(2, at=300)])
    content = _log(
        tmp_path,
        [
            ({"role": "system", "content": SYSTEM}, 1),
            ({"role": "user", "content": "go"}, 1),
            ({"role": "assistant", "content": "bad"}, 2),
            ({"role": "user", "content": "fix it"}, 2),
        ],
    )
    done = _map(events, content)
    assert [(r["purpose"], r["origin"]) for r in done.rows if r.get("content") == "fix it"] == [("system", "harness")]
    assert [r["purpose"] for r in done.rows].count("prompt") == 1


def test_loss_only_turn_lines_hang_on_its_last_loss_row(tmp_path):
    lost = dataclasses.replace(call(at=10), outcome="error")
    events = _events([_turn(1, attempts=[ev.attempt_dict(lost)], record=None)])
    content = _log(tmp_path, [({"role": "user", "content": "go"}, 1)])
    calls = lp.call_refs(events, HOST)
    assert calls.turns[1].success is None
    done = _map(events, content)
    assert [(r["purpose"], r["observation_ref"]) for r in done.rows] == [("prompt", calls.turns[1].last["entity_ref"])]


def test_assistant_rows_fall_back_to_the_last_row_and_unmapped_is_typed():
    lost = dataclasses.replace(call(at=10), outcome="error")
    message = {"role": "assistant", "content": "partial"}
    lossy = _turn(1, attempts=[ev.attempt_dict(lost)], record=None, message=message)
    unknown = _turn(2, known=False, message=message)
    done = _map(_events([lossy, unknown]), None)
    assert [r["purpose"] for r in done.rows] == ["response"]
    assert done.diagnostics["assistant_turn_unmapped"] == 1


def test_a_turn_without_a_model_call_row_types_its_content_lines(tmp_path):
    events = _events([_turn(1, known=False)])
    content = _log(tmp_path, [({"role": "user", "content": "go"}, 1)])
    done = _map(events, content)
    assert done.rows == [] and done.diagnostics["content_turn_unmapped"] == 1


def test_short_log_is_typed(tmp_path):
    events = _events([_turn(1), _turn(2, at=300)])
    content = _log(tmp_path, [({"role": "user", "content": "go"}, 1)])
    assert _map(events, content).diagnostics["content_log_short"] == 1
    assert _map(events, "").diagnostics["content_log_short"] == 1


def test_seq_gap_is_typed(tmp_path):
    events = _events([_turn(1)])
    content = _log(tmp_path, [({"role": "user", "content": "a"}, 1), ({"role": "tool", "content": "b"}, 1)])
    lines = content.splitlines()
    done = _map(events, lines[1] + "\n")
    assert done.diagnostics["content_seq_gap"] == 1 and len(done.rows) == 1


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        "[]",
        "null",
        "5",
        '{"seq": 1, "turn": 1, "message": "x"}',
        '{"seq": 1, "turn": 1}',
        '{"seq": 1, "turn": 1, "message": {"role": "robot", "content": "x"}}',
        '{"seq": true, "turn": 1, "message": {"role": "user", "content": "x"}}',
        '{"seq": 1, "turn": "1", "message": {"role": "user", "content": "x"}}',
        '{"seq": 1, "turn": true, "message": {"role": "user", "content": "x"}}',
        '{"seq": 1, "turn": 1, "message": {"role": "user", "content": null}}',
        '{"seq": 1, "turn": 1, "message": {"role": "tool", "content": ["x"]}}',
        "",
    ],
)
def test_malformed_lines_are_typed_never_raised(line):
    done = _map(_events([_turn(1)]), line + "\n")
    assert done.rows == [] and done.diagnostics["content_unreadable_line"] == 1


def test_a_tool_call_assistant_line_without_content_gives_no_diagnostics(tmp_path):
    events = _events([_turn(1)])
    content = _log(tmp_path, [({"role": "assistant", "tool_calls": [_tool_call()]}, 1)])
    assert "content" not in json.loads(content)["message"]
    done = _map(events, content)
    assert done.rows == [] and dict(done.diagnostics) == {"content_assistant_lines": 1}


def test_tool_input_canonicalised_and_not_json_fallback():
    message = {
        "role": "assistant",
        "tool_calls": [_tool_call(ARGS), _tool_call("{broken"), _tool_call(None), "x", {"function": 3}],
    }
    done = _map(_events([_turn(1, message=message)]), None)
    assert [r["content"] for r in done.rows] == [CANON, '"{broken"', "null", "null", "null"]
    assert done.diagnostics["tool_arguments_not_json"] == 4


def test_thinking_blocks_follow_reasoning_visibility():
    def rows(message):
        done = _map(_events([_turn(1, message={"role": "assistant", **message})]), None)
        return [r["content"] for r in done.rows if r["purpose"] == "thinking"]

    assert rows(
        {"thinking_blocks": [{"thinking": "a"}, {"thinking": ""}, {"type": "redacted"}], "reasoning_content": "z"}
    ) == ["a"]
    assert rows({"thinking_blocks": [{"type": "redacted"}], "reasoning_content": "z"}) == []
    assert rows({"thinking_blocks": [{"thinking": ""}], "reasoning_content": "z"}) == []
    assert rows({"reasoning_content": "z"}) == ["z"] and rows({"thinking_blocks": "x", "reasoning_content": "z"}) == ["z"]
    assert rows({"content": ""}) == []


def test_malformed_event_messages_never_raise():
    turns = [
        _turn(1, message="x"),
        {**_turn(2, message={"role": "assistant"}), "turn": "2"},
        _turn(3, message={"tool_calls": 5}),
    ]
    done = _map(_events(turns), None)
    assert done.rows == [] and done.diagnostics["assistant_turn_unmapped"] == 1


def test_withheld_policy_stores_no_payload(tmp_path):
    events, content = _round(tmp_path)
    withheld = HOST_RUN.replace('"content_policy": "full"', '"content_policy": "withheld"').encode()
    done = _map(events, content, withheld)
    assert done.rows and all(
        r["content_omitted_reason"] == "withheld_by_policy" and "content" not in r and r["content_bytes"] == 0
        for r in done.rows
    )


def test_local_run_host_maps_too(tmp_path):
    from tests.fixtures.turn_capture_litellm_cases import HOST_RUN_LOCAL

    events, content = _round(tmp_path)
    assert len(_map(events, content, HOST_RUN_LOCAL.encode()).rows) == 6


def test_deterministic(tmp_path):
    events, content = _round(tmp_path)
    assert _map(events, content).rows == _map(events, content).rows


def test_refused_and_deferred_match_map_run(tmp_path):
    assert isinstance(lt.map_transcripts({}, HOST, None), lp.Refused)
    assert isinstance(lt.map_transcripts(_events([]), None, None), lp.Deferred)
    early = _turn(1, message={"role": "assistant", "content": "x"})
    early["record"] = None
    early["attempts"] = [ev.attempt_dict(dataclasses.replace(call(), outcome="error", started_at_ms=PIN - 5000))]
    with pytest.raises(lp.ProducerHalt):
        lt.map_transcripts(_events([early]), HOST, None)


def test_an_empty_content_line_yields_no_row(tmp_path):
    content = _log(tmp_path, [({"role": "tool", "tool_call_id": "c", "content": ""}, 1)])
    assert _map(_events([_turn(1)]), content).rows == []


def test_tool_result_rows_reference_their_tool_call(tmp_path):
    events, content = _round(tmp_path)
    done = _map(events, content)
    calls = lp.call_refs(events, HOST)
    assert isinstance(calls, lp.CallRefs)
    (result,) = [r for r in done.rows if r["purpose"] == "tool_result"]
    assert result["observation_ref"] == f"{calls.session}/call/1/tool/0"
    assert "tool_result_unmatched" not in done.diagnostics
    other = content.replace('"tool_call_id": "call_1"', '"tool_call_id": "call_9"')
    assert other != content
    done = _map(events, other)
    (result,) = [r for r in done.rows if r["purpose"] == "tool_result"]
    assert result["observation_ref"] == calls.turns[2].success["entity_ref"]
    assert done.diagnostics["tool_result_unmatched"] == 1


def test_tool_refs_skip_turns_without_an_integer_number():
    message = {"tool_calls": [{"id": "a"}]}
    events = {"turns": [None, {"turn": "1", "message": message}, {"turn": 2, "message": message}]}
    assert lt._tool_refs(events, "s") == {(3, "a"): "s/call/2/tool/0"}
