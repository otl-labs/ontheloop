"""Mirror tests for scripts/telemetry_reads/persona_tools.py, through the telemetry_content CLI, with local fakes."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from scripts import telemetry_content as cli

pytestmark = pytest.mark.unit

_DAY = ["--from", "2026-10-01", "--to", "2026-10-01"]
_HEADS = {"2026-10-01": (11, "a" * 40), "2026-10-02": (22, "b" * 40)}


def _github(path: str) -> tuple[int, bytes]:
    """One pull request with a pushed head and an Actions run on each of two days."""
    if "/pulls/" in path:
        body: Any = {
            "head": {"ref": "f", "repo": {"full_name": "otl-labs/ontheloop"}},
            "created_at": "2026-10-01T10:00:00Z",
            "closed_at": "2026-10-02T10:00:00Z",
        }
    elif "/activity" in path:
        body = [{"timestamp": f"{day}T09:00:00Z", "after": sha} for day, (_, sha) in _HEADS.items()]
    else:
        day = path.split("created=")[1].split("&")[0]
        runs = [
            {
                "id": run_id,
                "run_attempt": 1,
                "conclusion": "failure",
                "event": "workflow_run",
                "head_branch": "main",
                "display_title": f"persona-verdict pull_request {sha}",
                "created_at": f"{created}T13:00:00Z",
                "updated_at": f"{created}T13:10:00Z",
            }
            for created, (run_id, sha) in _HEADS.items()
            if created == day
        ]
        body = {"workflow_runs": runs, "total_count": len(runs)}
    return 200, json.dumps(body).encode()


def _run_row(run_id: str, producer: str = "claude_code") -> dict[str, Any]:
    return {
        "persona": "code-review",
        "producer": producer,
        "model": "m",
        "agent_run_id": run_id,
        "session_id": f"S-{run_id}",
        "session_started_at": "2026-10-01T10:00:00+00:00",
        "branch": "b",
        "host_run_ref": None,
        "opened_at": None,
        "outcome": "success",
        "model_call_count": 1,
        "tokens_input_total": 10,
        "tokens_output_total": 5,
        "transcript_row_count": 2,
        "derivation_conflicted": False,
    }


def _tool_row(run_id: str, counts: dict[str, tuple[int, int]] | None) -> dict[str, Any]:
    entries = None
    if counts is not None:
        entries = [{"tool_name": name, "call_count": c, "error_count": e} for name, (c, e) in counts.items()]
    return {
        "agent_run_id": run_id,
        "session_id": f"S-{run_id}",
        "tool_calls_recorded": counts is not None,
        "tool_counts": entries,
    }


class Lister:
    def __init__(self, runs: list[dict[str, Any]], tools: list[dict[str, Any]]) -> None:
        self.runs, self.tools, self.verbs = runs, tools, []

    def named(self, verb: str, **p: Any) -> list[dict[str, Any]]:
        self.verbs.append(verb)
        return {"persona_runs_window": self.runs, "persona_tool_calls_window": self.tools}[verb]


class Content:
    """Search answers one hit per session and records which sessions were asked."""

    def __init__(self) -> None:
        self.sessions: list[str] = []

    def named(self, verb: str, **p: Any) -> list[dict[str, Any]]:
        self.sessions.append(p["session_id"])
        if verb == "session_transcript_masked":
            return [{"rows": [], "next_offset": None}]
        return [
            {
                "hits": [],
                "counts": {"total": 0},
                "rows_scanned": 1,
                "unscanned": [],
                "conflicts": [],
                "complete": True,
                "truncated": False,
                "next_from_row": None,
            }
        ]


def _persona(argv: list[str], lister: Lister, content: Any = None) -> tuple[int, str]:
    out = io.StringIO()
    code = cli.main(["persona", "code-review", *_DAY, *argv], reader=content or Content(), out=out, lister=lister)
    return code, out.getvalue()


def _three() -> Lister:
    runs = [_run_row("R1"), _run_row("R2"), _run_row("R3", "litellm")]
    tools = [_tool_row("R1", {"Bash": (3, 1), "Skill": (1, 0)}), _tool_row("R2", {"Read": (2, 0)}), _tool_row("R3", None)]
    return Lister(runs, tools)


def test_persona_tool_filter_lists_only_runs_that_called_the_tool() -> None:
    code, out = _persona(["--tool", "Bash"], _three())
    listed = [line for line in out.splitlines() if " S-R" in line]
    assert code == 0 and len(listed) == 1
    assert " S-R1 " in listed[0] and listed[0].endswith(" tool=Bash tool_calls=3 tool_errors=1")
    assert "totals runs=1 transcript_rows=2 conflicted=0" in out
    assert "tool_calls=" not in _persona(["--tool", "bash"], _three())[1]


def test_persona_tool_filter_reports_unrecorded_runs_apart() -> None:
    lister = _three()
    lister.runs.append(_run_row("R4"))
    code, out = _persona(["--tool", "Bash"], lister)
    lines = out.splitlines()
    assert code == 0 and lines[0] == "tool Bash: matched=1 recorded_without=1 not_recorded=1 unread=1"
    assert lines[1].startswith("not_recorded: the producer did not record tool calls for these runs")
    every = Lister([_run_row("R1")], [_tool_row("R1", {"Bash": (1, 0)})])
    assert "not_recorded: " not in _persona(["--tool", "Bash"], every)[1]


def test_persona_tool_filter_names_tools_seen_when_nothing_matches() -> None:
    names = {f"tool{i:02d}": (1, 0) for i in range(25)}
    lister = Lister([_run_row("R1")], [_tool_row("R1", names)])
    code, out = _persona(["--tool", "absent"], lister)
    (line,) = [ln for ln in out.splitlines() if ln.startswith("tool names seen: ")]
    assert code == 0 and line == "tool names seen: " + ", ".join(sorted(names)[:20]) + " (+5 more)"
    assert "tool names seen" not in _persona(["--tool", "Bash"], _three())[1]


def test_persona_without_tool_sends_no_tool_read() -> None:
    lister = _three()
    code, out = _persona([], lister)
    assert code == 0 and lister.verbs == ["persona_runs_window"]
    assert "tool_calls=" not in out and "totals runs=3" in out


def test_persona_tool_filter_narrows_counts_read_and_search() -> None:
    code, out = _persona(["--tool", "Bash", "--counts"], _three())
    assert code == 0 and "runs=1 " in out and " litellm " not in out
    content = Content()
    code, _ = _persona(["--tool", "Bash", "--search", "x"], _three(), content)
    assert code == 0 and content.sessions == ["S-R1"]
    lister = _three()
    code, out = _persona(["--tool", "Read", "--producer", "litellm", "--read"], lister, Content())
    assert code == 0 and "run R" not in out


class DayLister(Lister):
    """Answers each verb with only the rows whose run started inside the asked days, and records the spans."""

    def __init__(self, runs: list[dict[str, Any]], tools: list[dict[str, Any]]) -> None:
        super().__init__(runs, tools)
        self.spans: list[tuple[str, str, str]] = []

    def named(self, verb: str, **p: Any) -> list[dict[str, Any]]:
        self.spans.append((verb, p["day_from"], p["day_to"]))
        inside = {r["session_id"] for r in self.runs if p["day_from"] <= r["session_started_at"][:10] <= p["day_to"]}
        return [r for r in super().named(verb, **p) if r["session_id"] in inside]


def test_persona_tool_filter_reads_one_day_per_listed_run_day_with_pr() -> None:
    days = {"R1": ("2026-10-01", 11), "R2": ("2026-10-02", 22), "R9": ("2026-10-01", 99)}
    runs = [
        {**_run_row(name, "litellm"), "session_started_at": f"{day}T13:00:00+00:00", "workflow_run_id": ci}
        for name, (day, ci) in days.items()
    ]
    lister = DayLister(runs, [_tool_row(name, {"read_tree": (2, 0)}) for name in days])
    out = io.StringIO()
    argv = ["persona", "code-review", "--pr", "7", "--tool", "read_tree"]
    code = cli.main(argv, reader=Content(), out=out, lister=lister, get=_github)
    reads = [(first, last) for verb, first, last in lister.spans if verb == "persona_tool_calls_window"]
    assert code == 0 and reads == [("2026-10-01", "2026-10-01"), ("2026-10-02", "2026-10-02")]
    assert "tool read_tree: matched=2 recorded_without=0 not_recorded=0 unread=0" in out.getvalue()
    assert " S-R9 " not in out.getvalue()
