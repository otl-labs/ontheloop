"""CLAUDE.md pointer invariant: root CLAUDE.md is '@AGENTS.md\\n'; each folder CLAUDE.md pairs with its AGENTS.md."""

from __future__ import annotations

import posixpath
from collections.abc import Callable, Sequence
from pathlib import Path

from scripts.checks import _common, registry

_POINTER = b"@AGENTS.md\n"
_REGULAR_MODES = frozenset({"100644", "100755"})
_RULE_FILES = ("CLAUDE.md", "AGENTS.md")

TrackedEntry = tuple[str, str]


def check_claude_md_pointer_invariant(path: str = "CLAUDE.md") -> bool:
    """Return True iff the file at path contains exactly '@AGENTS.md\n'."""
    p = Path(path)
    if not p.is_absolute():
        p = _common.ROOT / p
    try:
        content = p.read_text(encoding="utf-8")
    except OSError:
        return False
    return content == "@AGENTS.md\n"


def _tracked_entries() -> list[TrackedEntry]:
    """Return (git mode, path) for every tracked file; raise RuntimeError on any failure (fail closed)."""
    try:
        result = _common.run(["git", "ls-files", "-s", "-z"], capture_output=True, cwd=_common.ROOT)
    except OSError as exc:
        raise RuntimeError(f"git could not run: {exc}") from exc
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", "replace") if isinstance(result.stderr, bytes) else str(result.stderr)
        raise RuntimeError(err.strip() or "git ls-files failed")
    raw = result.stdout if isinstance(result.stdout, bytes) else str(result.stdout).encode("utf-8", "surrogateescape")
    entries: list[TrackedEntry] = []
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, tab, name = record.partition(b"\t")
        fields = meta.split(b" ")
        if not tab or len(fields) != 3 or not name:
            raise RuntimeError(f"malformed ls-files record: {record!r}")
        entries.append((fields[0].decode("ascii", "replace"), name.decode("utf-8", "surrogateescape")))
    return entries


def _read_bytes(path: str) -> bytes:
    return (_common.ROOT / path).read_bytes()


def check_folder_rule_pairs(
    entries: Sequence[TrackedEntry], read: Callable[[str], bytes] = _read_bytes
) -> tuple[list[str], int]:
    """Return (FAIL lines, pairs examined) for the non-root CLAUDE.md / AGENTS.md files tracked in entries."""
    by_dir: dict[str, dict[str, str]] = {}
    for mode, path in entries:
        d, base = posixpath.split(path)
        if d and base in _RULE_FILES:
            by_dir.setdefault(d, {})[base] = mode
    fails: list[str] = []
    for d in sorted(by_dir):
        modes = by_dir[d]
        claude, agents = f"{d}/CLAUDE.md", f"{d}/AGENTS.md"
        if "AGENTS.md" not in modes:
            fails.append(f"{claude} has no sibling AGENTS.md")
            continue
        if "CLAUDE.md" not in modes:
            fails.append(f"{agents} has no sibling CLAUDE.md")
            continue
        irregular = [p for p, b in ((claude, "CLAUDE.md"), (agents, "AGENTS.md")) if modes[b] not in _REGULAR_MODES]
        if irregular:
            fails.extend(f"{p} is not a regular file" for p in irregular)
            continue
        unreadable = [p for p in (claude, agents) if not _readable(read, p)]
        if unreadable:
            fails.extend(f"{p} is unreadable" for p in unreadable)
            continue
        claude_bytes, agents_bytes = read(claude), read(agents)
        if claude_bytes == _POINTER or claude_bytes == agents_bytes:
            continue
        fails.append(f"{agents} differs from {claude}")
    return fails, len(by_dir)


def _readable(read: Callable[[str], bytes], path: str) -> bool:
    try:
        read(path)
    except OSError:
        return False
    return True


@registry.register("validate_claude_md_pointer_invariant", owner="platform")
def validate_claude_md_pointer_invariant(failed: list[str]) -> None:
    """Fail if root CLAUDE.md is not '@AGENTS.md\n' or a folder CLAUDE.md differs from its AGENTS.md."""
    print("\n=== CLAUDE.md pointer invariant ===")
    pair_fails: list[str]
    pairs = 0
    try:
        pair_fails, pairs = check_folder_rule_pairs(_tracked_entries())
    except RuntimeError as exc:
        pair_fails = [f"tracked-file query failed: {exc}"]
    registry.examined(1 + pairs, unit="claude_md_files")
    if not check_claude_md_pointer_invariant():
        print("  FAIL: CLAUDE.md must contain exactly '@AGENTS.md\\n'. Content diverges from expected pointer.")
        failed.append("CLAUDE.md pointer invariant")
    else:
        print("  PASS: CLAUDE.md is exactly '@AGENTS.md\\n'.")
    for line in pair_fails:
        print(f"  FAIL: {line}")
        failed.append(f"CLAUDE.md pointer invariant: {line}")
    if not pair_fails:
        print(f"  PASS: {pairs} folder CLAUDE.md/AGENTS.md pairs agree.")
