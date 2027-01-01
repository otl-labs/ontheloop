#!/usr/bin/env python3
"""UserPromptSubmit and PreToolUse hook: a telemetry alarm open for four hours stops agent work.

Rules: docs/contracts/telemetry-alarm-stop.yaml. At a turn's start it tells the agent that work is stopped. Before a tool it
refuses, with exit 2, an edit inside the repository, a git commit or push, and a file write through the GitHub MCP server,
unless this clone declared itself the repair. It never prints a permission decision. CI is never stopped. A crash or a missing
CLAUDE_PROJECT_DIR exits 1, which the harness shows and does not block on: a broken hook must not halt all work. A block ends
with the HOOK-BLOCK marker line (rule HB-1; grammar in src/turn_capture/markers.py).
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

_REMOTE_WRITE = re.compile(r"^mcp__github(-full)?__(push_files|create_or_update_file|delete_file)$")


def _project_dir() -> Path | None:
    value = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(value) if value and os.path.isabs(value) else None


def changes_the_repository(tool: str, tool_input: dict, root: Path) -> bool:
    from scripts.session.protected_action_match import EDIT_TOOLS
    from scripts.session.telemetry_stop import git_write

    if tool in ("Bash", "Monitor"):
        command = str(tool_input.get("command") or "")
        return ("commit" in command or "push" in command) and git_write(command)
    if tool in EDIT_TOOLS:
        target = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not isinstance(target, str):
            return True
        return Path(os.path.realpath(target)).is_relative_to(os.path.realpath(root))
    return _REMOTE_WRITE.match(tool) is not None


def main() -> int:
    payload = json.load(sys.stdin)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return 0
    root = _project_dir()
    if root is None:
        print("telemetry_stop: unavailable: CLAUDE_PROJECT_DIR is unset or not an absolute path", file=sys.stderr)
        return 1
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    prompt = payload.get("hook_event_name") == "UserPromptSubmit"
    given = payload.get("tool_input")
    if not prompt and not changes_the_repository(
        str(payload.get("tool_name")), given if isinstance(given, dict) else {}, root
    ):
        return 0
    from scripts.session import telemetry_stop as stop

    now = datetime.now(timezone.utc)
    held = stop.check(now)
    if held and prompt:
        held = stop.check(now, fresh=True)
    if not held or stop.repairing(now, held):
        return 0
    if prompt:
        output = {"hookEventName": "UserPromptSubmit", "additionalContext": stop.message(held)}
        print(json.dumps({"hookSpecificOutput": output}))
        return 0
    sys.stderr.write(f"BLOCKED by .claude/hooks/telemetry_stop.py: {stop.message(held)}\nHOOK-BLOCK v1 hook=telemetry_stop\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
