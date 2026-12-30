import hashlib
import inspect
import json
import os
from typing import Any

from src.persona_backends import events as ev
from tests.persona_backends import fakes


def test_header_turns_and_end():
    seen = []
    transport = fakes.ScriptedTransport([fakes.tool({"blob": "notes", "mode": "lines"}), fakes.final()])
    result, events = fakes.drive(transport, on_event=seen.append)
    head, first, second, end = events
    assert result["outcome"] == "success" and seen == events
    assert head["persona"] == "fixture_persona" and isinstance(head["started_at_ms"], int)
    assert head["rendered_prompt_sha256"] == hashlib.sha256(fakes.PROMPT.read_bytes()).hexdigest()
    assert first["kind"] == "tool" and first["tool_calls"] == ["read_input"] and first["attempts"][0]["outcome"] == "ok"
    assert second["kind"] == "terminal_valid" and second["record"]["tokens_input"] == 10
    assert end["outcome"] == "success" and end["turns_used"] == 2


def test_write_atomic_leaves_no_tmp_and_whole_document(tmp_path):
    path = tmp_path / "events.json"
    head = ev.header("c", "p", 1, "h", "i", 1)
    ev.write_atomic(path, head, [], None)
    assert json.loads(path.read_text())["end"] is None
    ev.write_atomic(path, head, [{"turn": 1}], ev.end_record("success", None, 1, 0, 2))
    assert json.loads(path.read_text())["end"]["turns_used"] == 1
    assert os.listdir(tmp_path) == ["events.json"]


def test_end_record_carries_error_only_when_given():
    assert "error" not in ev.end_record("success", None, 1, 0, 2)
    assert ev.end_record("aborted", None, 1, 0, 2, "outage")["error"] == "outage"


def test_attempt_and_probe_fields():
    fixed = ev.attempt_dict(fakes.attempt())
    assert (fixed["provider"], fixed["billing_shape"], fixed["started_at_ms"]) == ("p", "b", 1000)
    assert ev.header("c", "p", 1, "h", "i", 1)["tools_sha256"] is None
    tools = [{"type": "function", "function": {"name": "f"}}]
    assert (
        ev.header("c", "p", 1, "h", "i", 1, ev.tools_sha256(tools))["tools_sha256"]
        == hashlib.sha256(ev.canonical_json(tools).encode("utf-8")).hexdigest()
    )
    probe = fakes.record("warm_fetched_escape_hatch")
    transport = fakes.ScriptedTransport([fakes.final(failed_over=True, probe_record=probe)])
    _, events = fakes.drive(transport)
    assert events[1]["probe_record"]["role"] == "warm_fetched_escape_hatch"
    assert events[1]["record"]["response_id"] == "resp-1" and events[1]["attempts"][0]["provider"] == "p"
    _, plain = fakes.drive(fakes.ScriptedTransport([fakes.final()]))
    assert plain[1]["probe_record"] is None


def test_header_schema_two_and_capture_defaults():
    assert ev.header("c", "p", 1, "h", "i", 1)["schema"] == 2
    capture = ev.Capture()
    assert (capture.filled, capture.attempts, capture.in_flight, capture.record, capture.probe_record) == (
        False,
        [],
        None,
        None,
        None,
    )
    assert ev.Capture().attempts is not capture.attempts


def test_cancelled_dict_overrides_outcome_and_latency():
    fixed = ev.cancelled_dict(fakes.attempt(), 77)
    assert (fixed["outcome"], fixed["latency_ms"]) == ("cancelled", 77)
    assert (fixed["role"], fixed["attempt"], fixed["provider"], fixed["started_at_ms"]) == ("primary", 1, "p", 1000)


def test_turn_record_writes_reads_only_when_non_empty():
    reads = [{"tree": "head", "op": "list", "result": "ok"}, {"tree": "main", "op": "read", "result": "ok"}]
    params = inspect.signature(ev.turn_record).parameters
    args = {n: 0 for n, p in params.items() if p.default is inspect.Parameter.empty}
    assert "reads" not in ev.turn_record(**args) and "reads" not in ev.turn_record(**args, reads=[])
    assert ev.turn_record(**args, reads=reads)["reads"] == reads


def test_content_log_lines_creation_and_disablement(tmp_path):
    path = tmp_path / "events.json"
    assert ev.content_path(path) == tmp_path / "content.jsonl"
    log = ev.ContentLog(ev.content_path(path))
    assert not (tmp_path / "content.jsonl").exists()
    log.append({"role": "system", "content": "é"}, 1, 0)
    log.append({"role": "user", "content": object()}, 1, 0)
    log.append({"role": "user", "content": "later"}, 2, 1)
    log.close()
    log.close()
    lines = [json.loads(x) for x in (tmp_path / "content.jsonl").read_text().splitlines()]
    assert lines == [{"seq": 1, "turn": 1, "revision": 0, "message": {"role": "system", "content": "é"}}]
    assert log.disabled
    blocked = ev.ContentLog(tmp_path / "no" / "content.jsonl")
    blocked.append({"role": "user", "content": "x"}, 1, 0)
    assert blocked.disabled


def test_content_log_close_survives_a_broken_handle(tmp_path):
    class Broken:
        def close(self):
            raise OSError("boom")

    log = ev.ContentLog(tmp_path / "content.jsonl")
    log._handle = Broken()
    log.close()
    assert log._handle is None


def test_end_record_carries_wrap_up_only_when_given():
    assert "wrap_up" not in ev.end_record("success", None, 1, 0, 2)
    marker = {"notice_turn": 3, "turns_used_at_notice": 3, "tool_calls_refused": 0, "result_after_notice": True}
    assert ev.end_record("success", None, 1, 0, 2, wrap_up=marker)["wrap_up"] == marker


def test_turn_record_carries_input_reads_only_when_non_empty():
    names = [n for n, p in inspect.signature(ev.turn_record).parameters.items() if p.default is inspect.Parameter.empty]
    fields: dict[str, Any] = dict.fromkeys(names)
    rows = [{"blob": "notes", "start": 1, "end": 3}]
    assert "input_reads" not in ev.turn_record(**fields)
    assert "input_reads" not in ev.turn_record(**fields, input_reads=[])
    assert ev.turn_record(**fields, input_reads=rows)["input_reads"] == rows
