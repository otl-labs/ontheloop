"""The hook canary evidence source: a UserPromptSubmit hook prints the line AGENTS.md tells agents to look for."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".claude" / "hooks" / "hook_canary.sh"
LINE = "[hook_canary] repo hooks loaded"
COMMAND = 'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/hook_canary.sh"'
PAYLOAD = '{"session_id":"s","hook_event_name":"UserPromptSubmit","prompt":"hi"}'


def _run(stdin: str, project: Path = ROOT, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT)],
        input=stdin,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project), **extra},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _registers_canary(config: Path) -> bool:
    data = json.loads(config.read_text(encoding="utf-8"))
    return any(
        "hook_canary.sh" in hook.get("command", "") and hook.get("type") == "command"
        for group in data.get("hooks", {}).get("UserPromptSubmit", [])
        for hook in group.get("hooks", [])
    )


def test_canary_reads_hook_evidence_not_context() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    bullet = next(b for b in agents.split("\n- ") if b.startswith("**Hook canary"))
    assert "`[hook_canary]`" in bullet and "[session_start_" not in bullet
    for config in (ROOT / ".claude" / "settings.json", ROOT / ".claude" / "hooks" / "hooks.json"):
        assert _registers_canary(config), f"{config} registers no UserPromptSubmit hook_canary.sh"
    printed = json.loads(_run(PAYLOAD).stdout)["hookSpecificOutput"]["additionalContext"]
    assert printed.startswith("[hook_canary]")


def test_hook_prints_one_user_prompt_submit_context_line() -> None:
    result = _run(PAYLOAD)
    assert result.returncode == 0
    assert result.stderr == ""
    assert len(result.stdout.splitlines()) == 1
    assert json.loads(result.stdout) == {
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": LINE}
    }


@pytest.mark.parametrize("stdin", ["", "not json {"])
def test_hook_ignores_its_input_and_still_exits_zero(stdin: str) -> None:
    result = _run(stdin)
    assert result.returncode == 0
    assert result.stdout == _run(PAYLOAD).stdout


def _canary_commands(config: Path) -> list[dict[str, str]]:
    data = json.loads(config.read_text(encoding="utf-8"))
    return [
        hook
        for groups in data["hooks"].values()
        for group in groups
        for hook in group["hooks"]
        if "hook_canary" in hook["command"]
    ]


def _rendered_gate() -> str:
    spec = importlib.util.spec_from_file_location("plugin_hooks_canary", ROOT / ".claude" / "hooks" / "plugin_hooks.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.GATE)


def test_registered_command_and_literal_are_exact_in_both_configs() -> None:
    settings = ROOT / ".claude" / "settings.json"
    hooks = ROOT / ".claude" / "hooks" / "hooks.json"
    assert _canary_commands(settings) == [{"type": "command", "command": COMMAND}]
    assert _canary_commands(hooks) == [{"type": "command", "command": _rendered_gate() + COMMAND}]
    assert json.loads(_run(PAYLOAD).stdout)["hookSpecificOutput"]["additionalContext"] == LINE


@pytest.mark.parametrize("settings_loaded", [True, False])
def test_line_is_printed_once_whichever_list_is_loaded(settings_loaded: bool) -> None:
    lists = [".claude/hooks/hooks.json"] + ([".claude/settings.json"] if settings_loaded else [])
    env = {k: v for k, v in os.environ.items() if k != "ONTHELOOP_PROJECT_SETTINGS"}
    env |= {"CLAUDE_PROJECT_DIR": str(ROOT), "CLAUDE_PLUGIN_ROOT": str(ROOT / ".claude")}
    env |= {"ONTHELOOP_PROJECT_SETTINGS": "1"} if settings_loaded else {}
    printed = ""
    for name in lists:
        command = _canary_commands(ROOT / name)[0]["command"]
        done = subprocess.run(
            ["/bin/sh", "-c", command], input=PAYLOAD, env=env, cwd=ROOT, capture_output=True, text=True, check=True
        )
        printed += done.stdout
    assert printed.count(LINE) == 1


def _project(tmp_path: Path) -> Path:
    for name in ("bin/venv-python", ".claude/settings.json"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, tmp_path / name)
    shutil.copytree(ROOT / ".claude" / "hooks", tmp_path / ".claude" / "hooks", ignore=shutil.ignore_patterns("__pycache__"))
    return tmp_path


FAULTS: dict[str, Callable[[Path], object]] = {
    "a registered script is absent": lambda root: (root / ".claude/hooks/merge_gate.sh").unlink(),
    "a registered Python script does not compile": lambda root: (root / ".claude/hooks/never_on_main.py").write_text("def ("),
    "the settings do not parse": lambda root: (root / ".claude/settings.json").write_text("{"),
    "no script is registered": lambda root: (root / ".claude/settings.json").write_text('{"hooks": {}}'),
    "the check itself is absent": lambda root: (root / ".claude/hooks/hook_canary.py").unlink(),
}


def test_line_is_printed_by_the_python_the_guards_run_on(tmp_path: Path) -> None:
    root = _project(tmp_path)
    marker = tmp_path / "ran"
    python = tmp_path / "python"
    python.write_text(f'#!/bin/sh\necho "$1" >"{marker}"\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    done = _run(PAYLOAD, root, OTL_VENV_PYTHON=str(python))
    assert (done.returncode, done.stdout) == (0, _run(PAYLOAD).stdout)
    assert marker.read_text(encoding="utf-8").strip() == str(root / ".claude" / "hooks" / "hook_canary.py")
    absent = _run(PAYLOAD, root, OTL_VENV_PYTHON=str(tmp_path / "absent"))
    assert (absent.returncode, absent.stdout) == (1, "")


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_line_is_not_printed_when_the_check_fails(fault: str, tmp_path: Path) -> None:
    root = _project(tmp_path)
    assert LINE in _run(PAYLOAD, root, OTL_VENV_PYTHON=sys.executable).stdout
    FAULTS[fault](root)
    done = _run(PAYLOAD, root, OTL_VENV_PYTHON=sys.executable)
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr and "[hook_canary]" not in done.stderr


_HOOK = '"$CLAUDE_PROJECT_DIR/.claude/hooks/%s"'


def _command(text: str) -> dict[str, object]:
    return {"type": "command", "command": text}


@pytest.mark.parametrize(
    ("entry", "script", "printed"),
    [
        (_command(_HOOK % "a-b.py"), "a-b.py", True),
        (_command(_HOOK % "a-b.py"), None, False),
        (_command(_HOOK % "a.b.sh"), None, False),
        (_command(_HOOK % "sub/c.py"), None, False),
        (_command(_HOOK % "a b.py"), None, False),
        (_command(_HOOK % "a b.py"), "a b.py", True),
        (_command("bash .claude/hooks/gone.sh; true"), None, False),
        (_command("echo .claude/hooks/gone.sh.off .claude/hooks/gone.pyw"), None, True),
        ({"type": "command", "command": "bash", "args": ["${CLAUDE_PROJECT_DIR}/.claude/hooks/gone.sh"]}, None, False),
        ({"type": "prompt", "prompt": "p"}, None, True),
    ],
)
def test_registered_script_names_are_read_in_each_form(
    entry: dict[str, object], script: str | None, printed: bool, tmp_path: Path
) -> None:
    root = _project(tmp_path)
    hooks = [_command(_HOOK % "merge_gate.py"), entry]
    settings = {"hooks": {"Stop": [{"hooks": hooks}]}}
    (root / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    if script:
        (root / ".claude" / "hooks" / script).write_text("x = 1\n", encoding="utf-8")
    done = _run(PAYLOAD, root, OTL_VENV_PYTHON=sys.executable)
    assert (done.returncode, LINE in done.stdout) == (0 if printed else 1, printed)
