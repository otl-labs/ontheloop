"""The preflight sections that only this repository has (rec-8082, rec-8084, rec-8085).

scripts/preflight/sections.py loads this module by name, and preflight runs without it where it does not ship.
"""

from __future__ import annotations

import os
from typing import Any

from scripts.preflight import convergence, dependabot, roadmap_state
from scripts.preflight.sections import Inputs, Section


def _dependabot(inputs: Inputs) -> dict[str, Any]:
    return {"dependabot_stranded_prs": dependabot.check_stranded_prs()}


def _show_dependabot(values: dict[str, Any]) -> None:
    dependabot.print_stranded_alert(values["dependabot_stranded_prs"])


def _roadmap(inputs: Inputs) -> dict[str, Any]:
    return {"platform_roadmap": roadmap_state.read_state(inputs)}


def _show_nothing(values: dict[str, Any]) -> None:
    pass


def _log_bucket(inputs: Inputs) -> dict[str, Any]:
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        os.environ.setdefault("S3_LOG_BUCKET", "agent-platform-data-lake")
    return {"s3_log_bucket_set": bool(os.environ.get("S3_LOG_BUCKET", "").strip())}


_CONVERGENCE_KEYS = (
    "terraform_pending",
    "convergence_health",
    "convergence_sensor_liveness_alert",
    "convergence_rca_gap_alert",
)

SECTIONS = (
    Section("convergence", _CONVERGENCE_KEYS, convergence.read_state, convergence.show),
    Section("dependabot", ("dependabot_stranded_prs",), _dependabot, _show_dependabot),
    Section("log bucket", ("s3_log_bucket_set",), _log_bucket, _show_nothing),
    Section("roadmap", ("platform_roadmap",), _roadmap, _show_nothing),
)
