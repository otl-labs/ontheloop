#!/usr/bin/env python3
"""PreToolUse hook: block mutation tools while the project's checkout is on the 'main' branch.

Triggered for Edit, Write, MultiEdit, NotebookEdit, Bash and Monitor.

## Commands
A Bash or Monitor command is read with scripts/session/protected_action_shell.py, the reader the protected-action gate
uses, which returns every simple command the text runs. A git call is refused when its subcommand is in _VERBS, except
`git pull --ff-only`, the way to bring main up to date, and a lone --abort or --quit, the way out of a half-done one.
tests/hooks/test_never_on_main.py holds the table of forms. Text the reader cannot read, or any command when the reader
cannot be imported, is refused when it names git and one of those subcommands, and allowed otherwise.

## Which repository
Each call is judged by the branch of the repository it acts on: for an edit the one that holds the target, for git the
one its folder names (the payload's cwd, then cd, -C, --git-dir and GIT_DIR). Only the project's own repository counts
(CLAUDE_PROJECT_DIR), its linked worktrees and any folder inside it included; other repositories are left alone. A
folder the text leaves open, such as a variable, is judged as the payload's cwd. A cd that may not carry to the git call
(a subshell, pipe, background job or ||, or a missing folder before ; or a new line) is judged in the payload's cwd too.
A missing target key keeps blocking.

Behaviour:
- exit 0: allow tool invocation
- exit 2: block tool invocation (stderr is shown to the agent)

Failure modes are handled defensively: if the input JSON is malformed or
git is unavailable, the hook allows the tool to proceed rather than
blocking. A buggy hook should never halt all work for a sole developer.

## Known limitations (deliberate)
This is a sole-developer guardrail against accidental commits, not a
security perimeter. It reads the text of the call and nothing else, so git
or shell aliases are not seen, and a refspec push to main from another
branch is the push gate's to read.

## Testing
Set CLAUDE_HOOK_BRANCH_OVERRIDE=main to simulate being on main without
actually switching branches. This is a TEST-ONLY escape hatch - never
set this env var in your shell rc.

## Tool set
The file-editing tool names come from scripts.session.protected_action_match.EDIT_TOOLS (the one home), imported at
call time with the project root (CLAUDE_PROJECT_DIR) appended to sys.path. This hook therefore depends
on that module and its stdlib-only closure in the working tree. If the variable is
missing or the import fails for any reason, the hook degrades
to treating every tool except Bash and Monitor as mutating, a superset of the registered matchers, so it never blocks less.

Rule HB-1: every block message ends with its own versioned marker line; src/turn_capture/markers.py holds the grammar.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_SHELL_TOOLS = frozenset({"Bash", "Monitor"})
_VERBS = frozenset({"commit", "push", "merge", "pull", "cherry-pick", "revert", "am", "rebase"})
_WAYS_OUT = (["--abort"], ["--quit"])
# The options that leave `git pull --ff-only` unable to commit; any other, however spelled, is refused.
_PULL_PLAIN = frozenset(
    "--ff-only --no-rebase --rebase=false --quiet -q --verbose -v --progress --no-progress --prune -p --tags -t --no-tags"
    " --stat --no-stat --autostash --no-autostash".split()
)
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
_CD_MAY_NOT_CARRY = re.compile(r"\(|\|\||\|&|(?<![|&>])[|&](?![|&>])")
_GOES_ON_AFTER_FAILURE = re.compile(r"[;\n]")
_NAMES_A_VERB = re.compile(rf"\bgit\b.*\b(?:{'|'.join(sorted(_VERBS))})\b", re.DOTALL)
_OPEN_PATH = re.compile(r"[$`*?]|SUBSTX")


def _project_dir() -> Path | None:
    value = os.environ.get("CLAUDE_PROJECT_DIR", "")
    return Path(value) if value and os.path.isabs(value) else None


def _add_project_to_path() -> None:
    root = _project_dir()
    if root is None:
        raise ImportError("CLAUDE_PROJECT_DIR is unset or not an absolute path")
    if str(root) not in sys.path:
        sys.path.append(str(root))


def _edit_tools() -> frozenset[str] | None:
    try:
        _add_project_to_path()
        from scripts.session.protected_action_match import EDIT_TOOLS
    except Exception:
        return None
    return EDIT_TOOLS


def _is_mutating(tool_name: str) -> bool:
    edit_tools = _edit_tools()
    if edit_tools is None:
        return tool_name not in _SHELL_TOOLS
    return tool_name in edit_tools


def _git(where: str, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", where, *args],
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    return result.stdout.strip() or None if result.returncode == 0 else None


def _repository(where: str) -> str | None:
    found = _git(where, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.realpath(found) if found else None


def _on_main(where: str) -> bool:
    override = os.environ.get("CLAUDE_HOOK_BRANCH_OVERRIDE")
    return (override if override is not None else _git(where, "branch", "--show-current")) == "main"


def _existing_folder(path: str) -> str:
    path = os.path.realpath(path)
    while not os.path.isdir(path):
        path = os.path.dirname(path)
    return path


def _judged_on_main(where: str, cwd: str) -> bool:
    """Whether a call acting in the folder *where* acts on the project's repository with main checked out."""
    where = _existing_folder(where)
    root = _project_dir()
    project = os.path.realpath(root) if root else where
    if where != project:
        own, found = _repository(project), _repository(where)
        if own and found != own:
            if where.startswith(project + os.sep):
                where = project
            elif found or _repository(cwd):
                return False
    return _on_main(where)


def _git_call(
    words: list[str], assigned: Mapping[str, str], value_options: frozenset[str]
) -> tuple[str, list[str], list[str]]:
    """(subcommand, its arguments, the folders its global options and its own GIT_DIR=... name) of a git command."""
    folders: list[str] = []
    i = 1
    while i < len(words) and words[i].startswith("-"):
        name, eq, value = words[i].partition("=")
        if name in value_options and not eq:
            i += 1
            value = words[i] if i < len(words) else ""
        if name in ("-C", "--git-dir"):
            folders.append(value)
        i += 1
    return (words[i] if i < len(words) else ""), words[i + 1 :], [*folders, assigned.get("GIT_DIR", "")]


def _refused(verb: str, args: list[str]) -> bool:
    if verb not in _VERBS or args in _WAYS_OUT:
        return False
    if verb == "pull" and "--ff-only" in args:
        return "--" in args or any(arg.startswith("-") and arg not in _PULL_PLAIN for arg in args)
    return True


def _cd_may_not_carry(command: str, moved: str) -> bool:
    text = _QUOTED.sub("", command)
    if _CD_MAY_NOT_CARRY.search(text):
        return True
    return not os.path.isdir(moved) and bool(_GOES_ON_AFTER_FAILURE.search(text))


def _folders_of_refused_calls(command: str, cwd: str) -> list[str]:
    try:
        _add_project_to_path()
        from scripts.session.handoff_push_parse import GIT_ARG_GLOBALS
        from scripts.session.protected_action_shell import walk

        simples = walk(command, ("git",)).commands
    except Exception:
        return [cwd] if _NAMES_A_VERB.search(command) else []
    found: list[str] = []
    for simple in simples:
        if simple.command != "git":
            continue
        verb, args, named = _git_call(simple.words, simple.env, frozenset(GIT_ARG_GLOBALS) | {"--attr-source"})
        if not _refused(verb, args):
            continue
        steps = [simple.cwd or "", *named]
        folder = cwd
        for step in steps:
            folder = os.path.join(folder, os.path.expanduser(step)) if step else folder
        found.append(cwd if any(_OPEN_PATH.search(step) for step in steps) else folder)
        if simple.cwd and _cd_may_not_carry(command, os.path.join(cwd, os.path.expanduser(simple.cwd))):
            found.append(cwd)
    return found


def _folders_acted_on(tool_name: str, tool_input: dict[str, Any], cwd: str) -> list[str]:
    if _is_mutating(tool_name):
        target = tool_input.get("file_path") or tool_input.get("notebook_path")
        return [os.path.join(cwd, target) if isinstance(target, str) and target else cwd]
    if tool_name in _SHELL_TOOLS:
        command = tool_input.get("command")
        return _folders_of_refused_calls(command, cwd) if isinstance(command, str) else []
    return []


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0

    tool_name = payload.get("tool_name", "")
    cwd = payload.get("cwd") or os.getcwd()
    folders = _folders_acted_on(tool_name, payload.get("tool_input") or {}, cwd)
    if not any(_judged_on_main(folder, cwd) for folder in dict.fromkeys(folders)):
        return 0

    sys.stderr.write(
        f"BLOCKED by .claude/hooks/never_on_main.py: cannot use {tool_name} while on 'main' branch.\n"
        "On Claude Code on the web you are already on the harness-assigned session branch --\n"
        "verify with: git branch --show-current\n"
        "If the result is still 'main', stop and tell the operator; agents never create their own branch.\n"
        "To bring main itself up to date: git pull --ff-only\n"
        "See docs/contracts/git-ops.yaml for the full branching topology.\n"
        "HOOK-BLOCK v1 hook=never_on_main\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
# timing trial, never merged
