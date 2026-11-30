"""Hook and shim nodes for the validate launch guard (rec-5695, docs/plans/PLAN-validate-launch-guard.yaml)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from src.turn_capture.markers import format_hook_block_marker

ROOT = Path(__file__).resolve().parents[2]
SHIM = ROOT / ".claude" / "hooks" / "validate_launch_guard.sh"
HOOK = ROOT / ".claude" / "hooks" / "validate_launch_guard.py"
V = "bin/venv-python -m scripts.validate"
TRACKED = {"run_in_background": True, "timeout": 7200000}
TRANSCRIPT = {"transcript_path": "/root/.claude/projects/-home-user-x/s.jsonl", "cwd": "/home/user/x"}
_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_", "CC_"))}
_MARKER = format_hook_block_marker("validate_launch_guard")


def _payload(command: str, **flags: Any) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command, **flags}, **TRANSCRIPT}


def _run(root: Path, shim: Path, payload: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(shim)],
        input=json.dumps(payload),
        env={**_ENV, "CLAUDE_PROJECT_DIR": str(root)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _real(payload: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    return _run(ROOT, SHIM, payload)


def _stubbed(tmp_path: Path, payload: dict[str, Any], stub: str | None) -> subprocess.CompletedProcess[str]:
    hooks = tmp_path / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy(SHIM, hooks / SHIM.name)
    if stub is not None:
        (hooks / HOOK.name).write_text(stub, encoding="utf-8")
    venv = tmp_path / "bin" / "venv-python"
    venv.parent.mkdir()
    venv.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    venv.chmod(0o755)
    return _run(tmp_path, hooks / SHIM.name, payload)


def test_refuses_shell_detached_full_tier() -> None:
    done = _real(_payload(f"setsid nohup {V} > o 2>&1 & disown", **TRACKED))
    assert done.returncode == 2, done.stderr
    assert done.stderr.startswith("validate-launch-guard: refused (detached)")
    assert "run_in_background: true" in done.stderr and "timeout: 7200000" in done.stderr
    assert done.stderr.rstrip("\n").split("\n")[-1] == _MARKER
    assert done.stdout == ""


def test_refuses_untracked_full_tier() -> None:
    done = _real(_payload(V))
    assert done.returncode == 2, done.stderr
    assert done.stderr.startswith("validate-launch-guard: refused (untracked)")


def test_allows_tracked_full_tier() -> None:
    done = _real(_payload(V, **TRACKED))
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize(
    "stdin",
    [
        "not json",
        "[1, 2]",
        json.dumps({"tool_name": "Bash", "tool_input": {}}),
        json.dumps({"tool_name": "Edit", "tool_input": {"command": V, "file_path": "x"}}),
    ],
)
def test_malformed_input_allows(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stdin: str) -> None:
    spec = importlib.util.spec_from_file_location("validate_launch_guard", HOOK)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    assert module.main() == 0
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")


@pytest.mark.parametrize(
    "stub", ["import sys; sys.exit(1)", "import sys; sys.exit(124)", None], ids=["exit1", "exit124", "absent"]
)
def test_shim_fails_closed_on_full_tier(tmp_path: Path, stub: str | None) -> None:
    done = _stubbed(tmp_path, _payload(V), stub)
    assert done.returncode == 2, done.stderr
    assert "validate-launch-guard unavailable" in done.stderr
    assert done.stderr.rstrip("\n").split("\n")[-1] == _MARKER


def test_shim_fails_open_for_exempt_and_unrelated(tmp_path: Path) -> None:
    broken = "import sys; sys.exit(1)"
    assert _stubbed(tmp_path / "a", _payload(f"{V} --pre"), broken).returncode == 0
    assert _stubbed(tmp_path / "b", _payload(f"{V} --prefix-probe"), broken).returncode == 2
    deny = "import sys; sys.stderr.write('x'); sys.exit(2)"
    assert _stubbed(tmp_path / "c", _payload("ls"), deny).returncode == 0


def _registered(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    hooks = data["hooks"] if "hooks" in data else data
    found = []
    for group in hooks["PreToolUse"]:
        for hook in group["hooks"]:
            if "validate_launch_guard.sh" in hook.get("command", ""):
                found.append({"matcher": group["matcher"], "timeout": hook.get("timeout")})
    return found


@pytest.mark.parametrize("rel", [".claude/settings.json", ".claude/hooks/hooks.json"])
def test_hook_registered_for_bash_and_monitor(rel: str) -> None:
    found = _registered(ROOT / rel)
    assert len(found) == 1, found
    assert found[0]["timeout"] == 60
    matcher = re.compile(found[0]["matcher"])
    assert matcher.search("Bash") and matcher.search("Monitor")
    assert not any(matcher.search(t) for t in ("Edit", "Write", "MultiEdit", "NotebookEdit"))


def test_classifier_inside_executor_boundary() -> None:
    caps = yaml.safe_load((ROOT / "config/agent/executor/capabilities.yaml").read_text(encoding="utf-8"))
    patterns = caps["boundary_patterns"]
    for path in ("scripts/session/validate_launch_match.py", "tests/test_session_validate_launch_match.py"):
        assert any(p in path for p in patterns), path
