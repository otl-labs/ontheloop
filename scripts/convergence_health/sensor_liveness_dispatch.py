"""Cadence credit for the scheduled workflow dispatcher's bot runs (Decision 267 clause 6, rec-4233).

A sibling of sensor_liveness.py (which sits near its SLOC budget): for a workflow the dispatcher's register names,
the newest workflow_dispatch run on main whose actor is the dispatcher's bot counts as cadence alongside the newest
event=schedule run. A register row with `liveness_floor: tight` is judged on the cadence leg at a tight floor of two
periods plus the sensor's lag instead of the shared 24 h floor (rec-5126). Imports nothing from sensor_liveness.py.
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Callable, Optional

from scripts.convergence_health.record import _parse_utc
from src.data.handlers.workflow_dispatcher_handler import load_register

# The sensor samples hourly, and a run outside the credited population (a manual run) inside the dispatcher's skip window
# leaves a credited gap of two periods; the extra hour keeps both from alarming.
_SENSOR_LAG_SECONDS = 3600
_TIGHT = "tight"

_DEAD_QUERY = (
    "scripts.convergence_health.sensor_liveness_dispatch: dispatch-run query for {loop} returned nothing (Decision 55)."
)


def _bot_run(loop: str, caller: Callable[[str], Any], api_base: str, query_suffix: str, bot: str) -> Optional[dict]:
    actor = urllib.parse.quote(bot, safe="")
    data = caller(f"{api_base}/actions/workflows/{loop}/runs?event=workflow_dispatch&actor={actor}{query_suffix}&per_page=5")
    if not data:
        raise RuntimeError(_DEAD_QUERY.format(loop=loop))
    for run in data.get("workflow_runs") or []:
        login = (run.get("actor") or {}).get("login")
        if login != bot or run.get("head_branch") != "main":
            print(f"[sensor_liveness_dispatch] {loop}: run {run.get('id')} earns no cadence credit")
            continue
        return dict(run)
    return None


def newer_cadence_run(
    schedule_run: Optional[dict],
    loop: str,
    caller: Callable[[str], Any],
    api_base: str,
    query_suffix: str = "",
    register: Optional[dict] = None,
) -> Optional[dict]:
    register = register or load_register()
    workflows = {row["workflow"] for row in register["schedules"].values()}
    if loop not in workflows:
        return schedule_run
    bot_run = _bot_run(loop, caller, api_base, query_suffix, register["app"]["bot_login"])
    if bot_run is None:
        return schedule_run
    if schedule_run is None:
        return bot_run
    bot_ts = _parse_utc(str(bot_run.get("created_at") or ""))
    schedule_ts = _parse_utc(str(schedule_run.get("created_at") or ""))
    return bot_run if bot_ts > schedule_ts else schedule_run


def _validated_rows(register: dict) -> list[dict]:
    rows = list((register.get("schedules") or {}).items())
    seen: dict[str, str] = {}
    for name, row in rows:
        if "liveness_floor" in row and row["liveness_floor"] != _TIGHT:
            raise ValueError(f"schedule {name!r}: liveness_floor must be absent or 'tight', got {row['liveness_floor']!r}")
        workflow = row["workflow"]
        if workflow in seen:
            raise ValueError(f"schedules {seen[workflow]!r} and {name!r} both name workflow {workflow!r}")
        seen[workflow] = name
    return [row for _, row in rows]


def cadence_floor(loop: str, shared: int, period: int, query_suffix: str = "", register: Optional[dict] = None) -> int:
    """The cadence-leg threshold: `shared`, or for a register row with liveness_floor tight, the smaller of `shared` and
    2 x period + the sensor lag (a tightening only, Decision 235 cl.1). The success leg (non-empty query_suffix) keeps
    `shared` and reads nothing. Every row is validated on each read, so a bad row fails every caller."""
    if query_suffix:
        return shared
    rows = _validated_rows(register or load_register())
    if any(row["workflow"] == loop and row.get("liveness_floor") == _TIGHT for row in rows):
        return min(shared, 2 * period + _SENSOR_LAG_SECONDS)
    return shared


def fleet_floor(shared: int, stale: dict) -> int:
    """The fleet episode's threshold: the smallest of `shared` and every stale peer's own threshold. It depends on the
    stale set, so when tight peers recover while other peers stay stale the threshold rises back and a later update can
    lower the bucket (the open rec persists, nothing is muted)."""
    return min([shared, *(int(info["threshold_seconds"]) for info in stale.values())])
