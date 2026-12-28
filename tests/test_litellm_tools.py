"""litellm_tools' coverage home: the shared LT-3 block numbering and its import independence."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace

from src.turn_capture import litellm_producer, litellm_tools
from tests.fixtures.turn_capture_corpus import normalise
from tests.fixtures.turn_capture_litellm_cases import litellm_case_names, load_litellm_case


def test_numbering_helper_counts_tool_input_blocks():
    calls = [{"id": "a"}, {"id": "b"}]
    full = {"thinking_blocks": [{"thinking": "one"}, {"signature": "s"}], "content": "reply", "tool_calls": calls}
    assert litellm_tools.text_parts(full) == [("thinking", "one"), ("response", "reply")]
    assert litellm_tools.tool_input_indices(full) == [2, 3]
    assert litellm_tools.tool_input_indices({"content": None, "reasoning_content": "r", "tool_calls": calls}) == [1, 2]
    assert litellm_tools.tool_input_indices({"content": "", "tool_calls": calls}) == [0, 1]
    assert litellm_tools.tool_input_indices({"content": "done"}) == []
    assert litellm_tools.calls_of({"message": None}) == [] and litellm_tools.call_id("x") is None


def _tool_calls(rows):
    return [r for r in rows if r.get("observation_type") == "tool_call"]


def test_tool_rows_match_every_golden_case():
    seen = []
    for name in litellm_case_names():
        files, expected = load_litellm_case(name)
        events = json.loads(files["events.json"])
        mapped = litellm_producer.map_run(events, files["host-run.json"].encode(), files.get("content.jsonl"))
        assert _tool_calls(normalise(mapped.batches)) == _tool_calls(expected), name
        seen += _tool_calls(expected)
    assert {r["outcome"] for r in seen if r["event_kind"] == "close"} == {"success", "error", "blocked", "interrupted"}


def test_tool_rows_count_every_gap_in_their_inputs():
    pin = datetime(2026, 1, 1, tzinfo=UTC)
    call = {"id": "a", "function": {"arguments": "{}"}}
    read = {"function": {"name": "read_tree"}}
    turn = {"turn": 1, "ended_at_ms": 0, "message": {"tool_calls": [call, read]}, "reads": []}
    build = SimpleNamespace(
        turns=[turn],
        diag=Counter(),
        end=None,
        emitted=0,
        pin=pin,
        session="litellm:s",
        ctx=SimpleNamespace(producer="litellm", producer_version="litellm-3", parser_version=3),
        when=lambda ms: pin,
    )
    rows = litellm_tools.tool_rows(build, {}, None)
    assert [r["external_ref"] for r in rows][0] == "litellm:s/call/1/tool/0/tool_call_open"
    assert build.diag == {
        "tool_call_unclosed_time": 1,
        "tool_reads_unpaired": 1,
        "tool_call_unnamed": 1,
        "tool_call_unjoined": 2,
    }
    build.end, build.diag = {"ended_at_ms": 0}, Counter()
    litellm_tools.tool_rows(build, {}, None)
    assert "tool_call_unclosed_time" not in build.diag


def test_tools_module_imports_neither_sibling():
    probe = (
        "import sys, src.turn_capture.litellm_tools;"
        "print([m for m in sys.modules if m.endswith(('litellm_producer', 'litellm_transcripts'))])"
    )
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"
