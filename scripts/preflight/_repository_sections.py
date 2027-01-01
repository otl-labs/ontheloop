"""The preflight sections that only this repository has (rec-8082).

scripts/preflight/sections.py loads this module by name, and preflight runs without it where it does not ship.
"""

from __future__ import annotations

from typing import Any

from scripts.preflight import dependabot
from scripts.preflight.sections import Section


def _dependabot() -> dict[str, Any]:
    return {"dependabot_stranded_prs": dependabot.check_stranded_prs()}


def _show_dependabot(values: dict[str, Any]) -> None:
    dependabot.print_stranded_alert(values["dependabot_stranded_prs"])


SECTIONS = (Section("dependabot", ("dependabot_stranded_prs",), _dependabot, _show_dependabot),)
