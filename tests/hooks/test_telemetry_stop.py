"""Hook plumbing for the telemetry stop: what it refuses, what it says, and that it never stops CI or a turn by breaking."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.session import telemetry_stop as stop
from src.turn_capture.markers import hook_block_stems

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude/hooks/telemetry_stop.py"
HELD = [stop.Stop("rec-9001", "agent-platform-telemetry-reader-errors", "2027-01-05T09:00:00Z", "2027-01-05T13:00:00Z")]
WRITES: list[tuple[str, dict[str, Any] | None]] = [
    ("Bash", {"command": "git commit -m x"}),
    ("Bash", {"command": "git push -u origin HEAD"}),
    ("Monitor", {"command": "git commit -m x"}),
    ("Monitor", {"command": "cd /tmp && git push"}),
    ("Edit", {"file_path": str(ROOT / "README.md")}),
    ("NotebookEdit", {"notebook_path": str(ROOT / "a.ipynb")}),
    ("Edit", {"file_path": "README.md/../a.md", "extra": 1}),
    ("Edit", {"file_path": 5}),
    ("Edit", {}),
    ("Write", None),
    ("mcp__github__push_files", {}),
    ("mcp__github__create_or_update_file", {"owner": "someone", "repo": "else"}),
    ("mcp__github__delete_file", {}),
    ("mcp__github-full__push_files", {}),
    ("mcp__github-full__create_or_update_file", {}),
    ("mcp__github-full__delete_file", {}),
]
OTHERS: list[tuple[str, dict[str, Any] | None]] = [
    ("Bash", {"command": "git log -1"}),
    ("Bash", {"command": "bin/venv-python -m scripts.session.merge_pr --pr 1 --sha a"}),
    ("Write", {"file_path": "/tmp/notes.patch"}),
    ("Bash", {}),
    ("Bash", None),
    ("Bash", {"command": 5}),
    ("Monitor", {"command": "git log -1"}),
    ("Monitor", {}),
    ("Monitor", {"command": 5}),
    ("mcp__github__update_pull_request_branch", {"owner": "o", "repo": "r", "pullNumber": 1}),
    ("Bash", {"command": "git merge origin/main"}),
    ("ANewTool", {"file_path": str(ROOT / "README.md")}),
]


@pytest.fixture()
def run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(ROOT))
    monkeypatch.setattr(stop, "check", lambda _now, **_kw: list(HELD))
    monkeypatch.setattr(stop, "repairing", lambda _now, _held: False)
    spec = importlib.util.spec_from_file_location("telemetry_stop_hook", HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def call(payload: dict[str, Any]) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        code = module.main()
        return code, *capsys.readouterr()

    return call


def _tool(name: str, tool_input: dict[str, Any] | None) -> dict[str, Any]:
    return {"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": tool_input}


@pytest.mark.parametrize(("name", "tool_input"), WRITES)
def test_a_stop_refuses_repository_writes(
    run: Any, monkeypatch: pytest.MonkeyPatch, name: str, tool_input: dict[str, Any] | None
) -> None:
    monkeypatch.chdir(ROOT)
    code, out, err = run(_tool(name, tool_input))
    assert (code, out) == (2, "")
    assert "rec-9001" in err and "release" in err
    assert hook_block_stems(err) == ["telemetry_stop"]


@pytest.mark.parametrize(("name", "tool_input"), OTHERS)
def test_a_stop_leaves_reading_merging_and_outside_writes(run: Any, name: str, tool_input: dict[str, Any] | None) -> None:
    assert run(_tool(name, tool_input)) == (0, "", "")


def test_a_turn_starts_by_hearing_that_work_is_stopped(run: Any) -> None:
    code, out, _err = run({"hook_event_name": "UserPromptSubmit", "prompt": "carry on"})
    said = json.loads(out)["hookSpecificOutput"]
    assert code == 0 and said["hookEventName"] == "UserPromptSubmit"
    assert "AGENT WORK IS STOPPED: rec-9001" in said["additionalContext"]


@pytest.mark.parametrize("why", ["clear", "repair", "ci"])
def test_nothing_is_refused_when_clear_repairing_or_in_ci(run: Any, monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    if why == "clear":
        monkeypatch.setattr(stop, "check", lambda _now, **_kw: [])
    if why == "repair":
        monkeypatch.setattr(stop, "repairing", lambda _now, _held: True)
    if why == "ci":
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert run(_tool(*WRITES[0])) == (0, "", "")
    assert run({"hook_event_name": "UserPromptSubmit"}) == (0, "", "")


def test_without_a_project_the_hook_says_so_and_blocks_nothing(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR")
    code, _out, err = run(_tool(*WRITES[0]))
    assert code == 1 and "CLAUDE_PROJECT_DIR" in err


def test_a_command_that_cannot_be_parsed_is_shown_and_not_blocked(run: Any) -> None:
    with pytest.raises(ValueError):
        run(_tool("Bash", {"command": "git commit -m 'unclosed"}))


@pytest.mark.parametrize("registry", ["settings.json", "hooks/hooks.json"])
def test_both_registrations_cover_every_write_and_turn_start(registry: str) -> None:
    hooks = json.loads((ROOT / ".claude" / registry).read_text(encoding="utf-8"))["hooks"]
    mine = [g for g in hooks["PreToolUse"] if "telemetry_stop.py" in str(g["hooks"])]
    assert len(mine) == 1 and all(re.search(mine[0]["matcher"], name) for name, _ in WRITES)
    assert sum("telemetry_stop.py" in str(g["hooks"]) for g in hooks["UserPromptSubmit"]) == 1
