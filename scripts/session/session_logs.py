"""The append logs the session tools keep per clone: their names, their place, and the local write (rec-6938)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts import paths

METRICS_LOG_NAME = ".session-metrics-log.jsonl"
PLAN_AUDIT_LOG_NAME = ".plan-audit-log.jsonl"
# The same folder holds read caches with dated rows, so pruning names its files and never globs.
APPEND_LOGS = (METRICS_LOG_NAME, PLAN_AUDIT_LOG_NAME)


def log_path(name: str) -> Path:
    """The clone's own state folder (Decision 295 cl.2)."""
    return paths.role("logs") / name


def append_line(path: Path, entry: dict[str, Any]) -> None:
    """A failed write raises, so the postflight status line reads failed (Decision 299)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
