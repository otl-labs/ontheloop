"""The plan_critic scope_files index preamble (PLAN-plan-critic-turn-budget; rec-6256).

Pure, shell side, never in the persona image: for a plan and its scope blocks, a preamble that tells the critic where each
file sits in the blob, which repo paths the plan names outside its scope and how long they are, and an outline of long files,
so it reads by range instead of scanning. Never imports plan_input: the caller passes its path filter in. Nothing raises.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from scripts.personas import snapshot
from scripts.personas.reference_hits import MAX_FILE_BYTES, _parse

OUTLINE_MIN_LINES = 400
MAX_NAMED_PATHS = 60
MAX_OUTLINE_ENTRIES = 40
MAX_TIER_BYTES = 8 * 1024
ENTRY_CHARS = 80
TOKEN = re.compile(r"[A-Za-z0-9_./-]{3,200}")
EXTENSION = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,7}$")
YAML_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*:")
HEADING = re.compile(r"^#{1,6} ")
NO_CONTENT = "no content at main"
HEAD = "# Index of this blob (built by the shell, not the model)"
TAIL = "# end of index"


@dataclass(frozen=True)
class ScopeEntry:
    rel: str
    block: str
    text: str | None


@dataclass(frozen=True)
class _Named:
    rel: str
    status: str
    lines: int
    text: str | None


def _named_tokens(plan_text: str, scope: set[str], keep: Callable[[str], str | None]) -> list[str]:
    found: set[str] = set()
    for token in TOKEN.findall(plan_text):
        token = token.rstrip(".-")
        if "/" not in token or EXTENSION.search(token.rsplit("/", 1)[-1]) is None:
            continue
        rel = keep(token)
        if rel is not None and rel not in scope:
            found.add(rel)
    return sorted(found)


def _read_named(base: Path, rel: str, in_tree: Callable[[str], bool]) -> _Named:
    if not in_tree(rel):
        return _Named(rel, "missing at main", 0, None)
    try:
        info = os.lstat(base / rel)
    except (FileNotFoundError, NotADirectoryError):
        return _Named(rel, "missing at main", 0, None)
    except OSError:
        return _Named(rel, "unreadable at main", 0, None)
    if stat.S_ISREG(info.st_mode) and info.st_size > MAX_FILE_BYTES:
        return _Named(rel, "too large at main", 0, None)
    try:
        data = snapshot.read_bytes(base, rel)
        if data is None:
            return _Named(rel, "missing at main", 0, None)
        text = data.decode("utf-8")
    except (snapshot.SnapshotRefused, UnicodeDecodeError, OSError):
        return _Named(rel, "unreadable at main", 0, None)
    return _Named(rel, "ok", len(text.split("\n")), text)


def _spans(starts: list[tuple[str, int]], total: int) -> list[tuple[str, int, int]]:
    return [(name, a, (starts[i + 1][1] - 1 if i + 1 < len(starts) else total)) for i, (name, a) in enumerate(starts)]


def _outline(rel: str, text: str) -> list[tuple[str, int, int]] | None:
    lines = text.split("\n")
    if rel.endswith(".py"):
        parsed = _parse(text)
        return None if parsed is None else sorted(parsed, key=lambda d: (d[1], d[2]))
    if rel.endswith((".yaml", ".yml")):
        starts = [(line.split(":", 1)[0], n) for n, line in enumerate(lines, 1) if YAML_KEY.match(line)]
        return _spans(starts, len(lines))
    if rel.endswith(".md"):
        return _spans([(line.lstrip("# ").strip(), n) for n, line in enumerate(lines, 1) if HEADING.match(line)], len(lines))
    return None


def _outline_line(rel: str, text: str, shift: int) -> str:
    parsed = _outline(rel, text)
    if not parsed:
        return f"{rel}: (no outline)"
    entries = [f"{name} {a + shift}-{b + shift}"[:ENTRY_CHARS] for name, a, b in parsed[:MAX_OUTLINE_ENTRIES]]
    more = len(parsed) - len(entries)
    return f"{rel}: " + "; ".join(entries) + (f"; ({more} more)" if more > 0 else "")


def _render(
    entries: list[ScopeEntry], named: list[_Named], outlined: list[tuple[str, str]], offset: int, hidden: int
) -> tuple[list[str], int]:
    """The preamble's lines for a preamble of `offset` lines, and the byte size of tiers 2 and 3."""
    rows: list[str] = []
    starts: dict[str, int] = {}
    start = offset + 1
    for entry in entries:
        end = start + entry.block.count("\n")
        starts[entry.rel] = start
        size = f"{len(entry.text.split(chr(10)))} lines" if entry.text is not None else NO_CONTENT
        rows.append(f"{entry.rel} | blob lines {start}-{end} | {size}")
        start = end + 1
    two = [f"{n.rel} | {f'{n.lines} lines' if n.status == 'ok' else n.status}" for n in named]
    three = [_outline_line(rel, text, starts.get(rel, 0)) for rel, text in outlined]
    out = [HEAD, "# scope files: path | blob lines a-b | N lines", *rows]
    if two:
        out += ["# named outside scope (read with read_tree; file lines): path | N lines", *two]
    if three:
        out += [
            "# outline (files over 400 lines; ranges are blob lines for a scope file, file lines for a named file)",
            *three,
        ]
    if hidden:
        out.append(f"# {hidden} more not listed")
    out.append(TAIL)
    return out, sum(len(x.encode("utf-8")) + 1 for x in [*two, *three])


def build(
    entries: list[ScopeEntry],
    plan_text: str,
    base: Path,
    keep: Callable[[str], str | None],
    in_tree: Callable[[str], bool],
) -> str:
    """The preamble text, ending in a newline; every blob line range lands on its block's header."""
    tokens = _named_tokens(plan_text, {e.rel for e in entries}, keep)
    hidden = max(0, len(tokens) - MAX_NAMED_PATHS)
    named = [_read_named(base, rel, in_tree) for rel in tokens[:MAX_NAMED_PATHS]]
    outlined = [(e.rel, e.text) for e in entries if e.text is not None and len(e.text.split("\n")) > OUTLINE_MIN_LINES]
    outlined += [(n.rel, n.text) for n in named if n.text is not None and n.lines > OUTLINE_MIN_LINES]
    while True:
        offset = len(_render(entries, named, outlined, 0, hidden)[0])
        lines, size = _render(entries, named, outlined, offset, hidden)
        if size <= MAX_TIER_BYTES or not (outlined or named):
            return "\n".join(lines) + "\n"
        if outlined:
            outlined = outlined[:-1]
        else:
            named = named[:-1]
        hidden += 1
