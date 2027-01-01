"""Who reviews an edit to a reviewer's guidance file (Decision 280 cl.3, rec-5694).

A guidance file with text needs an owner in the code host's ownership file, whose review every edit then waits for. The
rule reads no contract and no record, so it holds in any project. Stdlib and the guidance module; no network, no model.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from scripts.personas import guidance

OWNERS = ".github/CODEOWNERS"
_OWNER = re.compile(r"@[\w.-]+(?:/[\w.-]+)?|[^@\s]+@[^@\s]+")


def applies(kind: str, slots: list[Any]) -> bool:
    """Whether every declared slot of a verdict persona is filled from its file."""
    return kind == "verdict" and bool(slots) and all(isinstance(slot, str) and guidance.reads_file(slot) for slot in slots)


def _matches(path: str, pattern: str) -> bool:
    """GitHub's reading: * stays in one folder, ** crosses folders, a name without a slash matches at any depth."""
    body = (
        re.escape(pattern.strip("/"))
        .replace(r"\*\*/", "(?:.*/)?")
        .replace(r"\*\*", ".*")
        .replace(r"\*", "[^/]*")
        .replace(r"\?", "[^/]")
    )
    depth = "" if "/" in pattern.rstrip("/") else "(?:.*/)?"
    end = "/.+" if pattern.endswith("/") else "" if pattern.endswith("*") else "(?:/.+)?"
    return re.fullmatch(depth + body + end, path) is not None


def owned(path: str, owners: str) -> bool:
    """Whether GitHub asks an owner to review path: the last line that matches decides.

    A line without an owner clears it. GitHub skips a line that holds anything but owners after its pattern.
    """
    found = False
    for line in owners.splitlines():
        parts = line.split("#", 1)[0].split()
        if parts and all(_OWNER.fullmatch(part) for part in parts[1:]) and _matches(path, parts[0]):
            found = len(parts) > 1
    return found


def _blank(path: Path) -> bool:
    try:
        return path.is_file() and not path.is_symlink() and not path.read_bytes().strip()
    except OSError:
        return False


def owner_failures(root: Path, persona: str) -> list[str]:
    """One line for a verdict persona's guidance files with text and no owner, or none; never raises.

    Whatever is not a readable blank file counts as text, a folder and an unreadable file included. A link has no owner, as
    its text can change elsewhere. An ownership file that can't be read owns nothing.
    """
    home = root / guidance.HOME.replace("<persona>", persona).replace("<slot>.md", "")
    try:
        text = (root / OWNERS).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    linked = home.is_symlink()
    files = [(f.relative_to(root).as_posix(), linked or f.is_symlink()) for f in sorted(home.glob("*")) if not _blank(f)]
    bare = [file for file, link in files if link or not owned(file, text)]
    return [f"guidance evidence: {persona}: no owner in {OWNERS} for {', '.join(bare)}"] if bare else []
