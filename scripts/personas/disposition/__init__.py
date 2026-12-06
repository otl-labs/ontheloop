"""Disposition pass of the dual-run backlog (rec-5994); lives outside scripts/personas/dual_run/, a registered reset source."""

from scripts.personas.disposition.derive import CELLS, Decision, NoLimit, coverage, decide, shares_run, write_records  # noqa: F401
from scripts.personas.disposition.gate import RUBRIC, digest, fact_holds, mark_of, require_gate
from scripts.personas.disposition.gate import gate as run_gate
from scripts.personas.disposition.packets import (
    PacketError,
    assign_tokens,
    build_fetch,
    clean_anchor,
    fetch_phase,
    step1_reason,
    title_from_text,
    write_packets,
)
from scripts.personas.disposition.report import headline, repeat_diagnostic
from scripts.personas.disposition.report import report as write_report
from scripts.personas.disposition.screen import sample, sample_decisive, tells

__all__ = [
    "CELLS",
    "Decision",
    "PacketError",
    "RUBRIC",
    "assign_tokens",
    "build_fetch",
    "clean_anchor",
    "coverage",
    "decide",
    "digest",
    "fact_holds",
    "fetch_phase",
    "headline",
    "mark_of",
    "repeat_diagnostic",
    "run_gate",
    "require_gate",
    "sample",
    "sample_decisive",
    "shares_run",
    "step1_reason",
    "tells",
    "title_from_text",
    "write_packets",
    "write_report",
    "write_records",
]
