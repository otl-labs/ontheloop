"""The litellm tool_call observations (rec-6102): rules LM-9..LM-12 over hand-built events and a driven backend run."""

from __future__ import annotations

import dataclasses
import inspect
import json
from pathlib import Path

from src.persona_backends import budget_notice, litellm_backend, repo_read
from src.persona_backends import events as ev
from src.turn_capture import litellm_producer as lp
from src.turn_capture import litellm_tools
from src.turn_capture import litellm_transcripts as lt
from tests.fixtures.turn_capture_litellm_cases import HOST_RUN, T0, call, rec
from tests.persona_backends.fakes import ScriptedTransport, drive, final, tool

PIN = T0 * 1000
HOST = HOST_RUN.encode()


def _calls(*names):
    return [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": "{}"}} for i, n in enumerate(names)]


def _turn(n, at, *, names=(), sizes=None, reads=None, known=True):
    message = {"role": "assistant", "content": None, "tool_calls": _calls(*names)} if names else {"content": "done"}
    return ev.turn_record(
        turn=n,
        role="primary",
        attempts=[ev.attempt_dict(call(at=at))],
        attempts_known=known,
        probe_turn=0,
        record=dataclasses.asdict(rec(n=n, at=at)),
        failed_over=False,
        finish_reason="stop",
        tool_calls=list(names),
        tool_result_bytes=[5] * len(names) if sizes is None else sizes,
        kind="tool" if names else "terminal_valid",
        revision=0,
        message=message,
        started_at_ms=PIN + at,
        ended_at_ms=PIN + at + 100,
        reads=reads,
    )


def _events(turns, end=True):
    head = ev.header("c.yaml", "fixture_persona", 3, "d" * 64, "e" * 64, PIN)
    final_ = ev.end_record("success", None, len(turns), 0, PIN + 900) if end else None
    return {"header": head, "turns": turns, "end": final_}


def _content(*replies, turn=2):
    lines = [
        {"seq": i, "turn": turn, "revision": 0, "message": {"role": "tool", "tool_call_id": f"c{i - 1}", "content": text}}
        for i, text in enumerate(replies, 1)
    ]
    return "".join(json.dumps(line) + "\n" for line in lines)


def _mapped(events, content=None):
    mapped = lp.map_run(events, HOST, content)
    assert isinstance(mapped, lp.Mapped)
    rows = [r for r in dict(mapped.batches)["telemetry_observations"] if r["observation_type"] == "tool_call"]
    return rows, mapped.diagnostics


def _closes(rows):
    return [
        (r["outcome"], json.loads(r["metadata"])["outcome_basis"], r["output_capture"])
        for r in rows
        if r["event_kind"] == "close"
    ]


def test_each_tool_call_emits_an_observation():
    events = _events([_turn(1, 10, names=("read_input", "read_input")), _turn(2, 300)])
    rows, diagnostics = _mapped(events)
    session = "litellm:gha:123456789/1/rca/1"
    assert [(r["event_kind"], r["name"], r["entity_ref"], r["sequence"]) for r in rows] == [
        (kind, "read_input", f"{session}/call/1/tool/{i}", i) for i in (0, 1) for kind in ("open", "close")
    ]
    hung = "resp-primary-1-10"
    assert [r["external_ref"] for r in rows] == [f"{hung}#{i}/tool_call_{kind}" for i in (0, 1) for kind in ("open", "close")]
    assert [r["source_ordinal"] for r in rows] == [3, 4, 5, 6]
    assert {r.get("parent_observation_ref") for r in rows} == {None}
    assert rows[0]["model"] == "deepseek-v4-flash" and "model" not in rows[1]
    meta = json.loads(rows[0]["metadata"])
    assert meta == {"round_calls": 2, "timing": "round", "tool_call_id": "c0", "turn": 1}
    assert not diagnostics


def test_close_outcome_reads_the_reply_prefix():
    events = _events([_turn(1, 10, names=("read_input",) * 3), _turn(2, 300)])
    rows, _ = _mapped(events, _content("error: blob is not declared", "refused: no", "1: line"))
    assert _closes(rows) == [
        ("error", "text", "unavailable"),
        ("blocked", "text", "unavailable"),
        ("success", "text", "unavailable"),
    ]
    capped = _events([_turn(1, 10, names=("read_tree",), reads=[{"result": "cap"}]), _turn(2, 300)])
    rows, _ = _mapped(capped, _content(""))
    assert _closes(rows) == [("error", "reads", "unavailable")]


def test_events_basis_without_content():
    turns = [_turn(1, 10, names=("read_input", "read_tree", "read_input"), sizes=[4, 4], reads=[{"result": "refused"}])]
    rows, diagnostics = _mapped(_events(turns + [_turn(2, 300)]))
    assert _closes(rows) == [
        ("success", "events", "unavailable"),
        ("error", "reads", "unavailable"),
        ("interrupted", "events", "no_result"),
    ]
    assert not diagnostics
    rows, diagnostics = _mapped(_events([_turn(1, 10, names=("read_tree", "read_tree"), reads=[{"result": "refused"}])]))
    assert [c[0] for c in _closes(rows)] == ["success", "success"] and diagnostics["tool_reads_unpaired"] == 1
    rows, diagnostics = _mapped(_events([_turn(1, 10, names=("read_tree",), known=False)]))
    assert diagnostics["tool_call_unjoined"] == 1 and rows[0]["external_ref"] == f"{rows[0]['entity_ref']}/tool_call_open"
    broken = _turn(1, 10, names=("read_input",))
    broken["message"]["tool_calls"] = [{"function": {"name": 7}}]
    rows, diagnostics = _mapped(_events([broken]))
    assert "name" not in rows[0] and diagnostics["tool_call_unnamed"] == 1
    assert "tool_call_id" not in json.loads(rows[0]["metadata"])


def test_round_timing_and_unclosed_time():
    first, second = _turn(1, 10, names=("read_input",)), _turn(2, 300)
    rows, _ = _mapped(_events([first, second]))
    opened, closed = (r["event_timestamp"] for r in rows)
    assert opened.microsecond == 110_000 and closed.microsecond == 300_000
    rows, diagnostics = _mapped(_events([first]))
    assert rows[1]["event_timestamp"].microsecond == 900_000 and "tool_call_unclosed_time" not in diagnostics
    rows, diagnostics = _mapped(_events([first], end=False))
    assert rows[1]["event_timestamp"] == rows[0]["event_timestamp"] and diagnostics["tool_call_unclosed_time"] == 1


def test_rows_carry_no_output_identity():
    events = _events([_turn(1, 10, names=("read_input",)), _turn(2, 300)])
    for content in (None, _content("secret file text")):
        rows, _ = _mapped(events, content)
        assert not any({"output_bytes", "output_sha256", "output_lines"} & set(r) for r in rows)
        assert "secret file text" not in json.dumps(rows, default=str)


def test_prefixes_match_the_backend_texts():
    assert budget_notice.REFUSAL.startswith(litellm_tools.REFUSED_PREFIX)
    assert 'return "error: unknown tool"' in inspect.getsource(litellm_backend)
    returns = [line for line in inspect.getsource(repo_read).splitlines() if "return" in line and "error" in line]
    assert returns and all(f'"{litellm_tools.ERROR_PREFIX} ' in line or 'f"error: ' in line for line in returns)


def test_open_joins_its_tool_input_row():
    message = {"role": "assistant", "content": "reading", "reasoning_content": "r", "tool_calls": _calls("read_input")}
    turn = _turn(1, 10, names=("read_input",))
    turn["message"] = message
    events = _events([turn, _turn(2, 300)])
    rows, _ = _mapped(events)
    done = lt.map_transcripts(events, HOST, None)
    assert isinstance(done, lt.Transcripts)
    (tool_input,) = [r for r in done.rows if r["purpose"] == "tool_input"]
    assert rows[0]["external_ref"].removesuffix("/tool_call_open") == tool_input["external_ref"]


def test_backend_logged_round_maps_outcomes(tmp_path: Path):
    log = ev.ContentLog(tmp_path / "content.jsonl")
    transport = ScriptedTransport([tool({"blob": "notes", "mode": "lines"}), tool({"blob": "nope", "mode": "lines"}), final()])
    result, turns = drive(transport, on_message=log.append)
    log.close()
    assert result["outcome"] == "success"
    head = ev.header("c.yaml", "fixture_persona", 3, "d" * 64, "e" * 64, 0)  # the fakes stamp records near the epoch
    events = {"header": head, "turns": [t for t in turns if "turn" in t], "end": None}
    rows, _ = _mapped(events, log.path.read_text(encoding="utf-8"))
    assert [(o, basis) for o, basis, _ in _closes(rows)] == [("success", "text"), ("error", "text")]
