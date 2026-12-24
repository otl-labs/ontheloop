import json

from tests.persona_backends import fakes
from tests.persona_backends.fakes import ScriptedTransport as T
from tests.persona_backends.fakes import drive, final, tool

READ = {"blob": "notes", "mode": "lines"}


def _log(tmp_path):
    from src.persona_backends.events import ContentLog

    path = tmp_path / "content.jsonl"
    return ContentLog(path), path


def _lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_every_sent_message_is_logged_in_order(tmp_path):
    log, path = _log(tmp_path)
    t = T([tool(READ), final("nope"), final()])
    result, _ = drive(t, on_message=log.append)
    assert result["outcome"] == "success"
    lines = _lines(path)
    assert [x["seq"] for x in lines] == list(range(1, 7))
    assert [x["message"]["role"] for x in lines] == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert lines[3]["message"]["tool_call_id"] == "call_1" and "1: line one" in lines[3]["message"]["content"]
    assert [x["turn"] for x in lines] == [1, 1, 2, 2, 3, 3]
    assert [x["revision"] for x in lines] == [0, 0, 0, 0, 1, 1]
    assert lines[0]["message"]["content"] == fakes.PROMPT.read_text(encoding="utf-8")
    assert lines[0]["message"] == t.calls[0]["messages"][0] and lines[-1]["message"] == t.calls[-1]["messages"][-1]


def test_unsent_messages_are_not_logged(tmp_path):
    log, path = _log(tmp_path)
    contract = fakes.budget_contract(tmp_path, 1)
    result, _ = drive(T([tool(READ)]), contract=contract, on_message=log.append)
    assert result["failure"] == "budget_exhausted"
    assert [x["message"]["role"] for x in _lines(path)] == ["system", "user"]


def test_content_log_write_error_never_fails_the_run(tmp_path):
    from src.persona_backends.events import ContentLog

    log = ContentLog(tmp_path / "missing" / "content.jsonl")
    result, _ = drive(T([final()]), on_message=log.append)
    assert result["outcome"] == "success" and log.disabled
    assert not (tmp_path / "missing").exists()
    good, path = _log(tmp_path)
    good.append({"role": "user", "content": "a"}, 1, 0)
    good.append({"role": "user", "content": "\ud800"}, 1, 0)
    good.append({"role": "user", "content": object()}, 1, 0)
    good.append({"role": "user", "content": "c"}, 1, 0)
    assert good.disabled and [x["seq"] for x in _lines(path)] == [1, 2]


def test_every_line_is_flushed_as_written(tmp_path):
    log, path = _log(tmp_path)
    log.append({"role": "system", "content": "s"}, 1, 0)
    assert len(_lines(path)) == 1
    log.append({"role": "user", "content": "u"}, 1, 0)
    assert len(_lines(path)) == 2


def test_no_message_means_no_file_and_none_sink_changes_nothing(tmp_path):
    log, path = _log(tmp_path)
    result, events = drive(T([final()]), materialised={"change_id": "c"}, on_message=log.append)
    assert result["failure"] == "input_incomplete" and not path.exists()
    plain, plain_events = drive(T([final()]))
    with_sink, sink_events = drive(T([final()]), on_message=log.append)
    assert plain == with_sink and [e.get("kind") for e in plain_events] == [e.get("kind") for e in sink_events]


def test_run_persona_writes_content_beside_events(tmp_path, monkeypatch):
    from scripts import run_persona
    from src.persona_backends.events import content_path

    monkeypatch.setenv(run_persona.HOST_MARKER, "1")
    monkeypatch.setattr("scripts.llm.litellm_transport.acomplete", T([tool(READ), final()]))
    inp = tmp_path / "in.json"
    inp.write_text(json.dumps(fakes.good_input()), encoding="utf-8")
    events = tmp_path / "events.json"
    args = ["--contract", str(fakes.FIXTURE), "--input", str(inp), "--events", str(events)]
    assert run_persona.main(args) == 0
    assert content_path(events) == tmp_path / "content.jsonl"
    assert [x["message"]["role"] for x in _lines(tmp_path / "content.jsonl")] == ["system", "user", "assistant", "tool"]
