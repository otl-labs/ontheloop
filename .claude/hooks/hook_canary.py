#!/usr/bin/env python3
"""Prints the hook canary line once every hook script settings.json registers is present and each Python one compiles."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

_LINE = "[hook_canary] repo hooks loaded"
# Matched inside one shell word, so a space here was quoted and belongs to the file's name.
_SCRIPT = re.compile(r"\.claude/hooks/[\w ./+-]+?\.(?:py|sh)(?![\w.-])")


def _project_dir() -> Path | None:
    value = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(value) if value and os.path.isabs(value) else None


def _words(hook: dict) -> list[str]:
    return [*shlex.split(hook.get("command", "")), *hook.get("args", [])]


def _check(root: Path) -> None:
    claude = root / ".claude"
    hooks = json.loads((claude / "settings.json").read_text(encoding="utf-8"))["hooks"]
    words = [word for groups in hooks.values() for group in groups for hook in group["hooks"] for word in _words(hook)]
    scripts = {name for word in words for name in _SCRIPT.findall(word)}
    if not scripts:
        raise LookupError("settings.json registers no hook script")
    for name in sorted(scripts):
        source = (root / name).read_bytes()
        if name.endswith(".py"):
            compile(source, name, "exec", dont_inherit=True)


def main() -> int:
    root = _project_dir()
    if root is None:
        sys.stderr.write("hook-canary: skipped: CLAUDE_PROJECT_DIR is unset or not an absolute path\n")
        return 0
    try:
        _check(root)
    except Exception as exc:
        sys.stderr.write(f"hook-canary: the hook check failed: {type(exc).__name__}: {exc}\n")
        return 1
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": _LINE}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
