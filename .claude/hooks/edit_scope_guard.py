#!/usr/bin/env python3
"""PreToolUse hook: block edits to files outside the active plan's declared Scope.

Activation:
  Set CLAUDE_ACTIVE_PLAN env var to the path of a PLAN-*.yaml (relative to repo root
  or absolute), OR write the path to .claude/active_plan (marker-file fallback).

Behaviour:
  No active plan declared  -> exit 0 ALLOW  (never wedges /plan, /orient, or ad-hoc work)
  Active plan declared:
    File in the plan's Scope -> exit 0 ALLOW
    File NOT in scope        -> exit 2 DENY  (fail-closed)
    Plan unreadable/invalid  -> exit 2 DENY  (fail-closed)
    Call cannot be judged    -> exit 2 DENY  (fail-closed; any other exit code would let the call through)

Applies to: the file-editing tools in protected_action_match.EDIT_TOOLS only (see Tool set below).
Bash is NOT gated -- the hook is for file mutations, not shell commands.
The target is read from file_path, then notebook_path (NotebookEdit's key), then path. It is judged by the file it
reaches: `..` and symlinks are resolved first, and a file outside the project root is never in scope.

Failure-mode: malformed input JSON -> exit 0 ALLOW (defensive, per never_on_main precedent).

## Known limitations (deliberate)
Activation (how /implement sets CLAUDE_ACTIVE_PLAN or the marker file) is a separate
integration concern.  This baseline ships the mechanism + registration + tests, inert until
a plan context is declared.

## Tool set
The file-editing tool names come from scripts.session.protected_action_match.EDIT_TOOLS (the one home), imported at
call time with the project root (CLAUDE_PROJECT_DIR) appended to sys.path. This hook therefore depends on that module
and its stdlib-only closure in the working tree. If the variable is missing or the import fails for any reason, the
hook degrades to treating every tool except Bash as a file mutation, a superset of the registered matcher, so it never
gates less; with the variable missing it then refuses, because it cannot find the active plan.

Rule HB-1: every block message ends with its own versioned marker line; src/turn_capture/markers.py holds the grammar.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _project_dir() -> Path | None:
    value = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(value) if value and os.path.isabs(value) else None


def _edit_tools(root: Path | None) -> frozenset[str] | None:
    if root is None:
        return None
    if str(root) not in sys.path:
        sys.path.append(str(root))
    try:
        from scripts.session.protected_action_match import EDIT_TOOLS
    except Exception:
        return None
    return EDIT_TOOLS


def _is_mutating(tool_name: str, edit_tools: frozenset[str] | None) -> bool:
    if edit_tools is None:
        return tool_name != "Bash"
    return tool_name in edit_tools


def _active_plan_path(root: Path) -> Path | None:
    """Return the active plan path from env var or marker file, or None if not set."""
    env = os.environ.get("CLAUDE_ACTIVE_PLAN", "").strip()
    if env:
        p = Path(env)
        return p if p.is_absolute() else root / p

    marker = root / ".claude" / "active_plan"
    if marker.exists():
        raw = marker.read_text(encoding="utf-8").strip()
        if raw:
            p = Path(raw)
            return p if p.is_absolute() else root / p

    return None


def _scope_from_plan(plan_path: Path) -> list[str] | None:
    """Parse the plan YAML and return the list of in-scope file paths, or None on parse error."""
    try:
        import yaml  # noqa: PLC0415

        data = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        scope_entries = data.get("scope") or []
        paths: list[str] = []
        for entry in scope_entries:
            if isinstance(entry, dict):
                f = entry.get("file", "")
                if f:
                    paths.append(str(f))
            elif isinstance(entry, str):
                paths.append(entry)
        return paths
    except Exception:
        return None


def _file_is_in_scope(file_path: str, scope: list[str]) -> bool:
    """Return True if file_path matches any scope entry (exact or prefix match)."""
    norm = file_path.lstrip("/")
    for entry in scope:
        entry_norm = entry.lstrip("/")
        if norm == entry_norm or norm.startswith(entry_norm.rstrip("/") + "/"):
            return True
    return False


def _reached_from_root(path: str, root: Path) -> str:
    """The file `path` reaches, relative to the real `root`; it starts with ../ when that file is outside."""
    real_root = os.path.realpath(root)
    return os.path.relpath(os.path.realpath(os.path.join(real_root, path)), real_root)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0  # malformed input -- allow (defensive)

    tool_name = payload.get("tool_name", "")
    root = _project_dir()
    if not _is_mutating(tool_name, _edit_tools(root)):
        return 0  # not a file-mutation tool -- always allow
    if root is None:
        sys.stderr.write(
            "BLOCKED by .claude/hooks/edit_scope_guard.py: CLAUDE_PROJECT_DIR is unset or not an absolute path, "
            "so the active plan cannot be found (fail-closed).\n"
            "HOOK-BLOCK v1 hook=edit_scope_guard\n"
        )
        return 2

    try:
        return _judge(payload.get("tool_input") or {}, root)
    except Exception as exc:
        sys.stderr.write(
            f"BLOCKED by .claude/hooks/edit_scope_guard.py: "
            f"this {tool_name} call could not be judged against the active plan (fail-closed): {exc!r}\n"
            "HOOK-BLOCK v1 hook=edit_scope_guard\n"
        )
        return 2


def _judge(tool_input: dict, root: Path) -> int:
    active = _active_plan_path(root)
    if active is None:
        return 0  # no active plan -- allow all edits

    # Active plan declared: parse scope and enforce.
    scope = _scope_from_plan(active)
    if scope is None:
        sys.stderr.write(
            f"BLOCKED by .claude/hooks/edit_scope_guard.py: "
            f"active plan {active} could not be read or parsed (fail-closed).\n"
            "Fix the plan file or unset CLAUDE_ACTIVE_PLAN / remove .claude/active_plan.\n"
            "HOOK-BLOCK v1 hook=edit_scope_guard\n"
        )
        return 2

    file_path = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path") or ""
    if not file_path:
        return 0  # no file path to check -- allow (e.g. Bash commands)

    rel_path = _reached_from_root(file_path, root)
    if not rel_path.startswith("../") and _file_is_in_scope(rel_path, scope):
        return 0

    # Exempt the active plan's own path: the implement flow edits the plan file itself (to set
    # implementation_declared after the graduation bookkeeping walk), and that edit must not
    # require every plan to list its own path in its own Scope as boilerplate.
    if rel_path == _reached_from_root(str(active), root):
        return 0

    sys.stderr.write(
        f"BLOCKED by .claude/hooks/edit_scope_guard.py: "
        f"{file_path!r} is outside the active plan's declared Scope.\n"
        f"Active plan: {active}\n"
        "To edit out-of-scope files: unset CLAUDE_ACTIVE_PLAN / remove .claude/active_plan, "
        "or add the file to the plan's Scope and re-activate.\n"
        "HOOK-BLOCK v1 hook=edit_scope_guard\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
