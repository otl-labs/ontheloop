#!/usr/bin/env python3
"""PreToolUse hook: refuse a session command that calls the ops writer directly -- a tripwire, never a control.

Exit 2 with the portal pointer on a match; every other path (other tools, malformed input, lexer errors, any exception,
a failed import) exits 0 with no output. A block ends with the HOOK-BLOCK marker line (rule HB-1; grammar in
src/turn_capture/markers.py). It never prints to stdout and never returns a permission decision.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_TOOLS = ("Bash", "Monitor")


def _project_dir() -> Path | None:
    value = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(value) if value and os.path.isabs(value) else None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict) or payload.get("tool_name") not in _TOOLS:
            return 0
        root = _project_dir()
        if root is None:
            sys.stderr.write("rec-writer-tripwire: skipped: CLAUDE_PROJECT_DIR is unset or not an absolute path\n")
            return 0
        if str(root) not in sys.path:
            sys.path.append(str(root))
        from scripts.session.rec_writer_match import classify

        tool_input = payload.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not isinstance(command, str):
            return 0
        hit = classify(command)
    except Exception:
        return 0
    if hit is None:
        return 0
    sys.stderr.write(
        f"rec-writer-tripwire: refused. This command calls the ops writer directly ({hit.shape}: {hit.token}).\n"
        "Recs and decisions are written only through the portal: bin/venv-python -m scripts.ops_data_portal "
        "(file_rec, update_rec, sync), which runs the checks the writer does not.\n"
        "No approval clears this refusal. If the portal lacks what you need, file a rec; if this match is wrong, "
        "tell the operator and file a rec naming the command.\n"
        "This hook is a tripwire, not a control (docs/contracts/ducklake_writer.yaml audit_invariants).\n"
        "HOOK-BLOCK v1 hook=rec_writer_tripwire\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
