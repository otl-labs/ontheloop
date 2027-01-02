"""The roadmap state in this repository's preflight report (rec-8084). Loaded by _repository_sections.py."""

from __future__ import annotations

from typing import Any

from scripts import paths
from scripts.preflight.sections import Inputs
from scripts.roadmap import platform_roadmap


def read_state(inputs: Inputs) -> dict[str, Any]:
    state = platform_roadmap.compute_state_dict(paths.role("roadmap"), latest_decision_ts=inputs.latest_decision_ts)
    if "error" in state:
        raise ValueError(f"the roadmap cannot be read: {state['error']}")
    return _slim_roadmap_state(state, full=(inputs.roadmap_detail == "full"))


def _slim_roadmap_state(state: dict, full: bool = False) -> dict:
    """Return actionable roadmap subsets for session workflows.

    slim (full=False, default -- used by /plan): next_eligible + strategic_pending only.
    Keeps the planning agent's payload lean; blocked_on_cd and gate_evaluations are absent.

    full (full=True -- used by /orient): entire computed state including in_progress, blocked,
    active_tier, blocked_on_cd, ratifiable_cds, and gate_evaluations. Uses .get() defaults so a
    roadmap state without candidate_decisions / cross_tier_gates is unaffected (Decision 93).
    """
    if full:
        return {
            "next_eligible": state.get("next_eligible", []),
            "strategic_pending": state.get("strategic_pending", []),
            "in_progress": state.get("in_progress", []),
            "blocked": state.get("blocked", []),
            "active_tier": state.get("active_tier"),
            "blocked_on_cd": state.get("blocked_on_cd", []),
            "ratifiable_cds": state.get("ratifiable_cds", []),
            "realized_but_pending_cds": state.get("realized_but_pending_cds", []),
            "gate_evaluations": state.get("gate_evaluations", []),
        }
    return {
        "next_eligible": state.get("next_eligible", []),
        "strategic_pending": state.get("strategic_pending", []),
    }
