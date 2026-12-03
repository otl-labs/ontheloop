"""Disposition pass of the dual-run backlog (rec-5994); lives outside scripts/personas/dual_run/, a registered reset source."""

from scripts.personas.disposition.derive import (
    CELLS,
    Decision,
    coverage,
    decide,
    gate,
    mark_of,
    report,
    require_gate,
    shares_run,
    write_records,
)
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
from scripts.personas.disposition.screen import sample, tells

__all__ = [
    "CELLS",
    "Decision",
    "PacketError",
    "assign_tokens",
    "build_fetch",
    "clean_anchor",
    "coverage",
    "decide",
    "fetch_phase",
    "gate",
    "mark_of",
    "report",
    "require_gate",
    "sample",
    "shares_run",
    "step1_reason",
    "tells",
    "title_from_text",
    "write_packets",
    "write_records",
]
