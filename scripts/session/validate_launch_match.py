"""Pure classifier for the validate launch guard -- no I/O (rec-5695, docs/plans/PLAN-validate-launch-guard.yaml).

decide() returns a Refusal for a scripts.validate launch that would die unseen or never report back, else None: any
shell-detached launch (--pre included), and a full-tier launch that is not the Bash tool's tracked background task
with timeout 7200000, goes through Monitor, or is started by a subagent. Built on protected_action_shell.walk().
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from scripts.session import protected_action_shell
from scripts.session.handoff_push_parse import (
    _basename,
    _find_balanced_spans,
    _shell_c_and_eval_args,
    _tokenize,
    strip_heredocs,
    strip_line_continuations,
)
from scripts.session.protected_action_shell import _normalise_tokens, interpreter_kind

EXEMPT = (
    "--pre",
    "--terraform-only",
    "--verifier-coverage",
    "--coverage",
    "--update-sloc-budgets",
    "-h",
    "--help",
)
DETACH = frozenset({"nohup", "setsid", "disown", "screen", "tmux", "at", "batch", "systemd-run", "daemonize", "coproc"})
TRACKED_TIMEOUT = 7200000
_SCRIPT_SUFFIX = "scripts/validate.py"
_MODULE = _SCRIPT_SUFFIX[: -len(".py")].replace("/", ".")
_NAMES_RE = re.compile(r"scripts\.validate(?![\w])|scripts/validate\.py")
_EXEMPT_RE = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(w) for w in EXEMPT) + r")(?![\w-])")
_TRACKED_FORM = "bin/venv-python -m scripts.validate as its own Bash call with run_in_background: true and timeout: 7200000"


@dataclass(frozen=True)
class Refusal:
    reason: str
    detail: str


def _launch_args(words: list[str]) -> list[str] | None:
    """The launch's own arguments when *words* run scripts.validate under Python's argv grammar, else None."""
    start = next((i for i, w in enumerate(words) if interpreter_kind(w) == "python"), None)
    if start is None:
        return None
    i = start + 1
    while i < len(words):
        word = words[i]
        if word == "-":
            return None
        if word.startswith("--"):
            i += 1
            continue
        if word.startswith("-") and len(word) > 1:
            consumed = 0
            for pos, letter in enumerate(word[1:], start=1):
                if letter not in "cmWX":
                    continue
                rest = word[pos + 1 :]
                if rest:
                    arg = rest
                elif i + 1 < len(words):
                    arg = words[i + 1]
                    consumed = 1
                else:
                    arg = ""
                if letter == "c":
                    return None
                if letter == "m":
                    return words[i + 1 + consumed :] if arg == _MODULE else None
                break
            i += 1 + consumed
            continue
        if word == _SCRIPT_SUFFIX or word.endswith("/" + _SCRIPT_SUFFIX):
            return words[i + 1 :]
        return None
    return None


def _detached_in(text: str) -> bool:
    text = strip_line_continuations(strip_heredocs(text))
    for tok in _normalise_tokens(_tokenize(text)):
        if tok == "&" or _basename(tok) in DETACH:
            return True
    return any(_detached_in(inner) for _, _, inner in _find_balanced_spans(text)) or any(
        _detached_in(arg) for arg in _shell_c_and_eval_args(text)
    )


def _unparsed(command: str) -> Refusal | None:
    if _NAMES_RE.search(command) and not _EXEMPT_RE.search(command):
        return Refusal("unparsed", "the command could not be parsed and names a scripts.validate launch")
    return None


def decide(tool_name: str, tool_input: Any, is_subagent: bool) -> Refusal | None:
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not _NAMES_RE.search(command):
        return None
    try:
        walked = protected_action_shell.walk(command)
        launches = [args for s in walked.commands if (args := _launch_args(s.words)) is not None]
        if not launches:
            return None
        detached = _detached_in(command)
    except ValueError:
        return _unparsed(command)
    if detached:
        return Refusal(
            "detached",
            "a shell-detached scripts.validate run dies unseen when the idle container is reclaimed; launch " + _TRACKED_FORM,
        )
    if all(any(a in EXEMPT for a in args) for args in launches):
        return None
    if is_subagent:
        return Refusal("subagent", "a subagent never gets the completion; hand the launch back to the parent session")
    if tool_name == "Monitor":
        return Refusal("monitor", "Monitor does not track the run; launch " + _TRACKED_FORM)
    if not (
        tool_input.get("run_in_background") is True
        and type(tool_input.get("timeout")) is int
        and tool_input["timeout"] == TRACKED_TIMEOUT
    ):
        return Refusal("untracked", "the full tier outruns a foreground call; launch " + _TRACKED_FORM)
    return None
