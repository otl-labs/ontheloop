"""The first-parent commits of a git ref, newest first."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_SEP = "\x1f"
_END = "\x1e"


@dataclass(frozen=True)
class Commit:
    sha: str
    committed_at: datetime
    subject: str
    body: str


def git_commits(root: Path, ref: str = "origin/main", since: datetime | None = None) -> list[Commit]:
    window = [f"--since={since.isoformat()}"] if since is not None else []
    proc = subprocess.run(
        ["git", "log", "--first-parent", *window, f"--format=%H{_SEP}%cI{_SEP}%s{_SEP}%B{_END}", ref],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )  # fmt: skip
    out = []
    for record in proc.stdout.split(_END):
        if record.strip():
            sha, stamp, subject, body = record.strip("\n").split(_SEP, 3)
            out.append(Commit(sha.strip(), datetime.fromisoformat(stamp).astimezone(timezone.utc), subject, body))
    return out
