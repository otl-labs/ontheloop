import json
import shutil
from pathlib import Path
from typing import Any

import yaml

from tests.persona_backends import fakes
from tests.persona_backends.fakes import FIXTURE, PROMPT, VALID, drive, final, good_input, tool
from tests.persona_backends.fakes import ScriptedTransport as T

NOTES = "diff --git a/one.py b/one.py\n+a\n\ndiff --git a/two.py b/two.py\n+b"
REVISE = json.dumps({"outcome": "success", "verdict": "REVISE", "findings": []})


def _contract(tmp_path: Path) -> Path:
    root = tmp_path / "whole"
    (root / "rendered").mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    data["budget"]["whole_reads"] = [{"blob": "notes", "headings": ["diff --git "], "verdicts": ["PROCEED"]}]
    data["failure_outputs"].append({"id": "changes_unread", "meaning": "A result came before every line was read."})
    contract = root / "fixture_persona.yaml"
    contract.write_text(yaml.safe_dump(data), encoding="utf-8")
    shutil.copy(PROMPT, root / "rendered" / "fixture_persona.txt")
    return contract


def _read(start: int | None = None, end: int | None = None):
    arguments: dict[str, Any] = {"blob": "notes", "mode": "lines"}
    arguments.update({k: v for k, v in (("start", start), ("end", end)) if v is not None})
    return tool(arguments)


def _run(tmp_path: Path, script: list):
    transport = T(script)
    result, events = drive(transport, good_input(NOTES), contract=_contract(tmp_path))
    return result, events, transport


def _kinds(events: list[dict]) -> list[str]:
    return [e["kind"] for e in events if "kind" in e]


def test_a_result_after_every_line_was_read_is_accepted(tmp_path):
    result, events, _ = _run(tmp_path, [_read(1, 2), _read(3), final()])
    assert result["outcome"] == "success"
    assert _kinds(events) == ["tool", "tool", "terminal_valid"]
    assert events[1]["input_reads"] == [{"blob": "notes", "start": 1, "end": 2}]
    assert events[2]["input_reads"] == [{"blob": "notes", "start": 3, "end": 5}]
    assert "input_reads" not in events[3]


def test_a_result_with_unread_lines_gets_one_reminder_and_is_accepted_once_they_are_read(tmp_path):
    result, events, transport = _run(tmp_path, [_read(1, 2), final(), _read(4, 5), final()])
    assert result["verdict"] == "PROCEED"
    assert _kinds(events) == ["tool", "terminal_held", "tool", "terminal_valid"]
    assert events[-1]["revisions_used"] == 0 and events[-1]["turns_used"] == 4
    held, reminder = transport.calls[2]["messages"][-2:]
    assert held == {"role": "assistant", "content": VALID}
    assert reminder["role"] == "user" and "notes lines: 4-5" in reminder["content"]
    assert reminder["content"].startswith("Result not accepted yet")
    assert sum("Result not accepted yet" in str(m.get("content")) for m in transport.calls[3]["messages"]) == 1


def test_a_revise_result_is_accepted_without_the_whole_read(tmp_path):
    result, events, transport = _run(tmp_path, [final(REVISE)])
    assert result["verdict"] == "REVISE" and _kinds(events) == ["terminal_valid"]
    assert len(transport.calls) == 1


def test_a_revise_after_the_reminder_is_accepted(tmp_path):
    result, events, _ = _run(tmp_path, [final(), final(REVISE)])
    assert result["verdict"] == "REVISE" and _kinds(events) == ["terminal_held", "terminal_valid"]


def test_a_review_that_skipped_a_changed_file_fails(tmp_path):
    result, events, transport = _run(tmp_path, [_read(1, 2), final(), final()])
    assert result["outcome"] == "failure" and result["failure"] == "changes_unread"
    assert "diff --git a/two.py b/two.py" in result["detail"] and "one.py" not in result["detail"]
    assert _kinds(events) == ["tool", "terminal_held", "terminal_held"]
    assert events[-1]["outcome"] == "failure" and events[-1]["failure"] == "changes_unread"
    assert events[-1]["revisions_used"] == 0 and len(transport.calls) == 3


def test_a_search_or_a_refused_read_serves_no_line(tmp_path):
    search = tool({"blob": "notes", "mode": "search", "query": "diff"})
    bad = tool({"blob": "notes", "mode": "lines", "start": 0})
    result, events, _ = _run(tmp_path, [search, bad, final(), final()])
    assert result["failure"] == "changes_unread" and "one.py" in result["detail"] and "two.py" in result["detail"]
    assert all("input_reads" not in e for e in events)


def test_a_failure_envelope_is_returned_without_a_reminder(tmp_path):
    envelope = json.dumps({"outcome": "failure", "failure": "injection_suspected", "detail": "d"})
    result, events, transport = _run(tmp_path, [final(envelope)])
    assert result["failure"] == "injection_suspected" and _kinds(events) == ["terminal_valid"]
    assert len(transport.calls) == 1


def test_an_invalid_reply_is_repaired_before_the_reminder(tmp_path):
    result, events, _ = _run(tmp_path, [final("not json"), final(), _read(), final()])
    assert result["outcome"] == "success"
    assert _kinds(events) == ["terminal_invalid", "terminal_held", "tool", "terminal_valid"]
    assert events[-1]["revisions_used"] == 1


def test_a_contract_without_whole_reads_is_unchanged():
    transport = T([_read(1, 1), final()])
    result, events = drive(transport, good_input(NOTES))
    assert result["outcome"] == "success" and _kinds(events) == ["tool", "terminal_valid"]
    assert all("input_reads" not in e for e in events)
    assert fakes.FIXTURE.read_text(encoding="utf-8").count("whole_reads") == 0
