"""Plain data shapes shared by the dual-run modules (no I/O)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

LANE_REFERENCE = "in_session"
LANE_CANDIDATE = "actions"


@dataclass(frozen=True)
class Finding:
    file: str
    line: int | None
    severity: str | None
    finding_id: str | None = None


@dataclass(frozen=True)
class Review:
    """One lane's verdict on one head: a run_ref's verdict row and its findings."""

    run_ref: str
    verdict: str | None
    findings: tuple[Finding, ...]
    parsed: bool
    dirty: bool | None = None
    definition_sha256: str | None = None
    served_model: str | None = None
    run_outcome: str = "verdict"

    @property
    def usable(self) -> bool:
        return self.parsed and self.verdict in ("PROCEED", "REVISE") and self.run_outcome == "verdict"


@dataclass
class HeadFacts:
    """Everything the pairing reads about one head of a PR."""

    sha: str
    committed_at: float
    in_session: list[Review] = field(default_factory=list)
    actions: list[Review] = field(default_factory=list)
    actions_created_at: float | None = None
    runs: list[dict[str, Any]] = field(default_factory=list)
    ci_runs: list[dict[str, Any]] = field(default_factory=list)
    update_branch: bool = False
    is_tip: bool = False


@dataclass
class PrFacts:
    number: int
    branch: str
    state: str
    merged_at: float | None
    closed_at: float | None
    changed_paths: tuple[str, ...]
    heads: list[HeadFacts]


@dataclass
class HeadResult:
    head_sha: str
    actions_run_ref: str | None
    in_session_run_ref: str | None
    outcome: str
    skip_reason: str | None = None
    created_at: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)
