"""The staged-transcript grammar shared by the run job, the ingest verb and the sweep (rec-6084; stdlib only).

One definition of the staging key, the session_ref shape a staged run may carry, the body cap and the status-file
grammar, so the three parties that name a staged object never restate it.
"""

from __future__ import annotations

import re
from typing import NamedTuple

STAGING_ROOT = "transcript-staging"
PERSONA_VERDICT_SURFACE = "persona-verdict"
LAYOUT_VERSION = "v1"
JOBS = ("run", "run-fallback")
RUN_ID_PATTERN = re.compile(r"[0-9]{1,20}")
ROUTE_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
BODY_CAP_BYTES = 48 * 1024 * 1024
LITELLM_PRODUCER = "litellm"

STAGED = "staged"
SKIPPED_CLASSES = frozenset({"no_events", "deferred", "refused", "body_cap"})
FAILED_CLASSES = frozenset({"assume", "denied", "network", "timeout", "error"})
_KIND_CLASSES = {"skipped": SKIPPED_CLASSES, "failed": FAILED_CLASSES}
UNREADABLE = "unreadable"


class StagingStatus(NamedTuple):
    kind: str
    cls: str | None


def staging_key(run_id: str, run_attempt: int, job: str, route: str) -> str:
    """transcript-staging/persona-verdict/v1/<run_id>/<run_attempt>/<job>/<route>.json; ValueError on any bad field."""
    if not isinstance(run_id, str) or RUN_ID_PATTERN.fullmatch(run_id) is None:
        raise ValueError("run_id")
    if not isinstance(run_attempt, int) or isinstance(run_attempt, bool) or run_attempt < 1:
        raise ValueError("run_attempt")
    if job not in JOBS:
        raise ValueError("job")
    if not isinstance(route, str) or ROUTE_PATTERN.fullmatch(route) is None:
        raise ValueError("route")
    return f"{STAGING_ROOT}/{PERSONA_VERDICT_SURFACE}/{LAYOUT_VERSION}/{run_id}/{run_attempt}/{job}/{route}.json"


def session_ref_pattern(run_id: str, run_attempt: int, job: str) -> re.Pattern[str]:
    """litellm:gha:<run_id>/<run_attempt>/<job>/<digits>, the only session_ref a staged run's rows may carry."""
    staging_key(run_id, run_attempt, job, "route")
    return re.compile(re.escape(f"{LITELLM_PRODUCER}:gha:{run_id}/{run_attempt}/{job}/") + r"[0-9]+")


def status_name(route: str) -> str:
    if not isinstance(route, str) or ROUTE_PATTERN.fullmatch(route) is None:
        raise ValueError("route")
    return f"transcript-{route}.status"


def format_status(kind: str, cls: str | None = None) -> str:
    if kind == STAGED and cls is None:
        return STAGED
    if cls in _KIND_CLASSES.get(kind, frozenset()):
        return f"{kind} {cls}"
    raise ValueError("status")


def parse_status(text: str) -> StagingStatus:
    """The status a status file's text names; kind "unreadable" for any text outside the grammar."""
    parts = text.strip().split(" ") if isinstance(text, str) else []
    if parts == [STAGED]:
        return StagingStatus(STAGED, None)
    if len(parts) == 2 and parts[1] in _KIND_CLASSES.get(parts[0], frozenset()):
        return StagingStatus(parts[0], parts[1])
    return StagingStatus(UNREADABLE, None)


__all__ = [
    "BODY_CAP_BYTES",
    "FAILED_CLASSES",
    "JOBS",
    "LAYOUT_VERSION",
    "LITELLM_PRODUCER",
    "PERSONA_VERDICT_SURFACE",
    "ROUTE_PATTERN",
    "RUN_ID_PATTERN",
    "SKIPPED_CLASSES",
    "STAGED",
    "STAGING_ROOT",
    "StagingStatus",
    "UNREADABLE",
    "format_status",
    "parse_status",
    "session_ref_pattern",
    "staging_key",
    "status_name",
]
