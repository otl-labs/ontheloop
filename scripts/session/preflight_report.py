"""The session preflight report: where it is kept, and the one way to write it (rec-5958)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from scripts import paths

logger = logging.getLogger(__name__)

_NAME = ".preflight-report.json"


def report_path() -> Path:
    """The clone's own state folder (Decision 295 cl.2)."""
    return paths.role("logs") / _NAME


def _delete_superseded_copy() -> None:
    """A copy left at the old place looks fresh to whoever still opens it there."""
    old = paths.current().project_root / "logs" / _NAME
    try:
        old.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("preflight_report: could not delete the old report %s: %s", old, exc)


def write_report(report: dict[str, Any]) -> Path:
    path = report_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    _delete_superseded_copy()
    return path
