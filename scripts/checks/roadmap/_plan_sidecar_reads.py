"""Which approved-text sidecars one validate_plan_documents run may leave unread (rec-7734).

Three git reads per run stand in for two git shows per sidecar. The answer is an absence test: a sidecar skips its
lookup only when neither the diff nor the untracked list names it and its base copy is a blob. Anything unsure --
a failed command, an unreadable listing, no base, no held read -- keeps the full lookup, which asks for the approval
record (Decision 246 cl.3).
"""

from __future__ import annotations

import os
import re

from scripts.checks import _common
from scripts.roadmap import approved_text

_BLOB_LINE = re.compile(rb"[0-9a-f]+ blob [0-9]+")

_Read = tuple[set[bytes], set[bytes]]  # (paths the diff or the untracked list names, paths whose base copy is a blob)

# base -> its read (None when unusable) while a run holds one; None itself outside a run.
_held: dict[str, _Read | None] | None = None


def hold() -> None:
    global _held
    _held = {}


def release() -> None:
    global _held
    _held = None


def _git(*args: str, stdin: bytes | None = None) -> bytes | None:
    result = _common.run(["git", *args], cwd=_common.ROOT, input=stdin, capture_output=True)
    return result.stdout if result.returncode == 0 else None


def _read(base: str) -> _Read | None:
    where = approved_text.SIDECAR_DIR
    present = [os.fsencode(f"{where}/{p.name}") for p in (_common.ROOT / where).glob("*.yaml")]
    diff = _git("diff", "-z", "--name-status", "--no-renames", base, "--", where)
    untracked = _git("ls-files", "-z", "--others", "--exclude-standard", "--", where)
    checked = _git("cat-file", "--batch-check", stdin=b"".join(os.fsencode(base) + b":" + rel + b"\n" for rel in present))
    if diff is None or untracked is None or checked is None:
        return None
    records = diff.split(b"\0")[:-1]  # status, path, status, path, ...
    lines = checked.split(b"\n")[:-1]  # one per path asked about
    if len(records) % 2 or len(lines) != len(present):
        return None
    listed = set(records[1::2]) | set(untracked.split(b"\0"))
    return listed, {rel for rel, line in zip(present, lines) if _BLOB_LINE.fullmatch(line)}


def untouched(slug: str, base: str | None) -> bool:
    """True only when this run's read shows the sidecar in neither list and its base copy present."""
    rel = approved_text.sidecar_rel(slug)
    # A symlink's base copy is its target path, which the diff does not compare with the words read through it.
    if _held is None or base is None or (_common.ROOT / rel).is_symlink():
        return False
    if base not in _held:
        _held[base] = _read(base)
    read = _held[base]
    if read is None:
        return False
    listed, blobs = read
    return os.fsencode(rel) not in listed and os.fsencode(rel) in blobs
