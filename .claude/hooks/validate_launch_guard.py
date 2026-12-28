#!/usr/bin/env python3
"""PreToolUse hook: refuse a scripts.validate launch that would die unseen or never report back (rec-5695).

PLUMBING ONLY: the classifier is scripts/session/validate_launch_match.py. Exit 0 with no output allows; exit 2 with
the reason on stderr refuses. It never prints to stdout and never returns a permission decision. Malformed input, other
tools and a missing command exit 0. The registered command is validate_launch_guard.sh, which prints the HOOK-BLOCK
marker and maps a failure of this file to a refusal for full-tier-looking payloads.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_TOOLS = ("Bash", "Monitor")
REMEDY = (
    "Launch the full tier as its own Bash call with run_in_background: true and timeout: 7200000 from the top-level "
    "session, with no &, nohup, setsid or disown; say it started and end the turn (AGENTS.md, tracked-launch rule)."
)


def _project_dir() -> Path | None:
    value = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(value) if value and os.path.isabs(value) else None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") not in _TOOLS:
        return 0
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        return 0
    root = _project_dir()
    if root is None:
        sys.stderr.write("validate-launch-guard: unavailable: CLAUDE_PROJECT_DIR is unset or not an absolute path\n")
        return 1
    if str(root) not in sys.path:
        sys.path.append(str(root))
    from scripts.session.validate_launch_match import decide

    hit = decide(payload["tool_name"], tool_input, bool(payload.get("agent_id")))
    if hit is None:
        return 0
    sys.stderr.write(f"validate-launch-guard: refused ({hit.reason}).\n{hit.detail}\n{REMEDY}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
