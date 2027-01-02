"""Generated companions for the wording check: write in the scratch tree the files a build would regenerate.

The derived class of the mechanical-conflicts contract (read through scripts.session.rebase_resolve) lists each generated
file and its generator. Every generator runs on the placed words, so a hand edit to a listed file never reaches the fast
tier, and a generated file is admitted as a change only because its bytes come from its generator.
"""

from __future__ import annotations

import shlex
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path

from scripts.session import rebase_resolve

_TAIL_CHARS = 300

Runner = Callable[[list[str], Path, int], "subprocess.CompletedProcess[str]"]


class DerivedFileError(Exception):
    """The table cannot be read or a generator failed; the message is the reason."""


def generators(tree: Path) -> dict[str, str]:
    """{generated file: generator command} of `tree`; empty in a project without the table.

    The table never lists itself: a hand edit to it could otherwise admit any file.
    """
    try:
        return {
            path: command
            for path, command in rebase_resolve.load_classes(tree).derived.items()
            if path != rebase_resolve.CONTRACT
        }
    except ValueError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return {}
        raise DerivedFileError(f"the table of generated files cannot be read: {exc}") from exc


def _argv(command: object) -> list[str]:
    try:
        argv = shlex.split(command) if isinstance(command, str) else []
    except ValueError as exc:
        raise DerivedFileError(f"generator {command!r} is not a command: {exc}") from exc
    if not argv:
        raise DerivedFileError(f"generator {command!r} is not a command")
    return argv


def settle(tree: Path, commands: Iterable[str], runner: Runner, timeout: int) -> None:
    """Run each distinct generator once in `tree`, in the order given."""
    done_commands: list[str] = []
    for command in commands:
        argv = _argv(command)
        if command in done_commands:
            continue
        done_commands.append(command)
        try:
            done = runner(argv, tree, timeout)
        except subprocess.TimeoutExpired as exc:
            raise DerivedFileError(f"{command} timed out after {timeout} s") from exc
        except OSError as exc:
            raise DerivedFileError(f"{command} could not start: {exc}") from exc
        if done.returncode != 0:
            tail = ((done.stderr or "") + (done.stdout or "")).strip()[-_TAIL_CHARS:]
            raise DerivedFileError(f"{command} failed in the scratch tree: {tail}")
# timing trial, never merged
