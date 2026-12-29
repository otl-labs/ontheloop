"""Every registered hook command names its interpreter and its script by full path under the project folder."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = ROOT / ".claude" / "settings.json"
HOOKS_FILE = ROOT / ".claude" / "hooks" / "hooks.json"
SCRIPT = r'"\$CLAUDE_PROJECT_DIR/(\.claude/hooks/\w+\.{})"'
ANCHORED = re.compile(
    rf'(?:bash {SCRIPT.format("sh")}|"\$CLAUDE_PROJECT_DIR/bin/venv-python" {SCRIPT.format("py")})(?: [\w-]+)*'
)


def _plugin() -> ModuleType:
    spec = importlib.util.spec_from_file_location("plugin_hooks_anchored", ROOT / ".claude" / "hooks" / "plugin_hooks.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _commands(path: Path) -> list[tuple[str, str]]:
    hooks: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))["hooks"]
    return [(event, hook["command"]) for event, groups in hooks.items() for group in groups for hook in group["hooks"]]


def _anchored(command: str) -> bool:
    match = ANCHORED.fullmatch(command)
    return match is not None and (ROOT / (match[1] or match[2])).is_file()


def test_every_hook_command_is_project_dir_anchored() -> None:
    plugin = _plugin()
    notices = (plugin.NOTICE_SESSION_START, plugin.NOTICE_PROMPT)
    registered = _commands(SETTINGS)
    rendered = [(event, command) for event, command in _commands(HOOKS_FILE) if command not in notices]
    assert len(rendered) == len(registered) + 1
    assert all(command.startswith(plugin.GATE) for _, command in rendered)
    listed = registered + [(event, command.removeprefix(plugin.GATE)) for event, command in rendered]
    assert [pair for pair in listed if not _anchored(pair[1])] == []


@pytest.mark.parametrize(
    "command",
    [
        "bash .claude/hooks/hook_canary.sh",
        "bin/venv-python .claude/hooks/never_on_main.py",
        '"$CLAUDE_PROJECT_DIR/bin/venv-python" .claude/hooks/never_on_main.py',
        'bin/venv-python "$CLAUDE_PROJECT_DIR/.claude/hooks/never_on_main.py"',
        'python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/never_on_main.py"',
        'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/no_such_hook.sh"',
        'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/hook_canary.sh" docs/x',
        "bash '$CLAUDE_PROJECT_DIR/.claude/hooks/hook_canary.sh'",
        "bash $CLAUDE_PROJECT_DIR/.claude/hooks/hook_canary.sh",
    ],
)
def test_a_command_written_another_way_is_reported(command: str) -> None:
    assert not _anchored(command)


def test_each_kind_of_script_takes_its_own_interpreter() -> None:
    assert not _anchored('bash "$CLAUDE_PROJECT_DIR/.claude/hooks/never_on_main.py"')
    assert not _anchored('"$CLAUDE_PROJECT_DIR/bin/venv-python" "$CLAUDE_PROJECT_DIR/.claude/hooks/hook_canary.sh"')
