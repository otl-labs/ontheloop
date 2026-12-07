"""Per-peer isolation for the scheduled-loop liveness sweep (rec-6000, audit SL-03).

A sibling module (Decision 128 decompose-by-default; the sensor_liveness_success.py precedent).
`assess_peers` assesses each peer's cadence and success legs inside one try per peer, so one
unreadable peer (a dead runs query, no git history, an unclassifiable cron) is named in
`unreadable` and never stops the other peers' assessment. An unreadable peer counts as neither
stale nor fresh: a dead query still fails loud -- the peer is named and the step reds (__main__),
it is never read as fresh (Decision 55).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from scripts.convergence_health import sensor_liveness
from scripts.convergence_health.sensor_liveness_success import assess_success_leg

_Info = dict[str, Any]


def assess_peers(
    peers: dict[str, list[str]],
    caller: Callable[[str], Any],
    runner: Callable[[list[str]], str],
    now: datetime,
    api_base: str,
    states: dict[str, str],
) -> tuple[dict[str, _Info], dict[str, _Info], dict[str, str]]:
    """Return (cadence, success, unreadable), each keyed by peer. A peer is in cadence and success
    (both legs read) or in unreadable, never both."""
    cadence: dict[str, _Info] = {}
    success: dict[str, _Info] = {}
    unreadable: dict[str, str] = {}
    for loop, crons in sorted(peers.items()):
        try:
            c_info = sensor_liveness._assess_peer(loop, crons, caller, runner, now, api_base)
            c_info["state"] = states.get(loop)
            c_info["leg"] = "cadence"
            s_info = assess_success_leg(loop, crons, caller, runner, now, api_base)
            s_info["state"] = states.get(loop)
            s_info["leg"] = "success"
        except Exception as exc:  # noqa: BLE001
            unreadable[loop] = f"{type(exc).__name__}: {exc}"
            continue
        cadence[loop] = c_info
        success[loop] = s_info
    return cadence, success, unreadable
