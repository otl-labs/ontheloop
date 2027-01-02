"""The preflight sections that only this repository has (rec-8082, rec-8084).

scripts/preflight/sections.py loads this module by name, and preflight runs without it where it does not ship.
"""

from __future__ import annotations

from typing import Any

from scripts.preflight import dependabot, roadmap_state
from scripts.preflight.sections import Inputs, Section


def _dependabot(inputs: Inputs) -> dict[str, Any]:
    return {"dependabot_stranded_prs": dependabot.check_stranded_prs()}


def _show_dependabot(values: dict[str, Any]) -> None:
    dependabot.print_stranded_alert(values["dependabot_stranded_prs"])


def _roadmap(inputs: Inputs) -> dict[str, Any]:
    return {"platform_roadmap": roadmap_state.read_state(inputs)}


def _show_nothing(values: dict[str, Any]) -> None:
    pass


SECTIONS = (
    Section("dependabot", ("dependabot_stranded_prs",), _dependabot, _show_dependabot),
    Section("roadmap", ("platform_roadmap",), _roadmap, _show_nothing),
)
