"""The plan_critic re-scout coupling (PLAN-plan-critic-add; T4.29 c1): the critic runs only after a matching scout verdict.

Kept out of route.py. decide() runs only when the critic is routed. The selected scout lane must hold a non-BLOCK scout
verdict for this head's scout inputs, else the critic leaves routes and enters the rescout_blocked list, which post
turns into an advisory "re-scout required" check with no model call. in_session reads the head plan's last scout row
against the fingerprint rescout computes over main (the barrier's own comparison, imported never re-derived, Decision 288
cl.2); actions keeps the critic only for a scout verdict carried from an earlier head, so a push (the planner's redraft)
sits between the scout run and the critic (operator 2026-11-28 15:14 UTC). Any doubt blocks with reason unreadable.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.checks.roadmap import _plan_rescout_barrier as barrier
from scripts.personas import rescout, route
from scripts.roadmap import plan_document
from scripts.session import merge_checks

CRITIC = "plan_critic"
SCOUT = "decision_scout"
IN_SESSION = "in_session"
ACTIONS = "actions"
BLOCK = "BLOCK"
UNREADABLE = "unreadable"


def _entry(lane: str, reason: str, scout_fp: str = "", head_fp: str = "") -> dict[str, str]:
    return {
        "route": CRITIC,
        "lane": lane,
        "reason": reason,
        "scout_fingerprint": scout_fp,
        "head_fingerprint": head_fp,
    }


def _lane(main_root: Path) -> str | None:
    try:
        text = (main_root / route.CONFIG).read_text(encoding="utf-8")
    except OSError:
        return None
    sources = merge_checks.verdict_sources(text)
    lane = sources.get(SCOUT) if isinstance(sources, dict) else None
    return lane if lane in (IN_SESSION, ACTIONS) else None


def _in_session(
    lane: str,
    routes_doc: dict[str, Any],
    resolution: dict[str, Any],
    inputs: dict[str, dict[str, str | None]] | None,
    main_root: Path,
    repo: str,
    token: str | None,
) -> dict[str, str] | None:
    plan_paths = list(routes_doc.get("plan_paths") or [])
    try:
        if inputs is None:
            inputs = rescout.head_inputs(repo, token, str(resolution["head_sha"]), plan_paths)
        item = inputs[plan_paths[0]]
        data = route.parse_plan(item["plan"])
        if data is None or not isinstance(data.get("schema_version"), int):
            return _entry(lane, UNREADABLE)
        if data["schema_version"] < barrier.FINGERPRINT_MIN_SCHEMA_VERSION:
            return _entry(lane, UNREADABLE)
        doc = plan_document.PlanDocument.model_validate(data)
        head_fp = rescout.fingerprints({plan_paths[0]: item}, main_root, [])[plan_paths[0]]
    except Exception:  # noqa: BLE001 - a fetch, parse, validation or fingerprint fault blocks (nothing runs on doubt)
        return _entry(lane, UNREADABLE)
    scout = barrier._last_scout(doc)  # noqa: SLF001 - the barrier's one extractor of the last scout row
    recorded = str(scout.scout_input_fingerprint or "") if scout is not None else ""
    if scout is None:
        return _entry(lane, "no_scout", "", head_fp)
    findings: list[str] = []
    barrier._compare(findings, doc.slug, scout, head_fp)  # noqa: SLF001
    if findings:
        return _entry(lane, "scout_stale", recorded, head_fp)
    if scout.verdict == BLOCK:
        return _entry(lane, "scout_block", recorded, head_fp)
    return None


def _actions(lane: str, routes_doc: dict[str, Any]) -> dict[str, str] | None:
    if SCOUT in (routes_doc.get("routes") or []):
        return _entry(lane, "scout_routed")
    found = next((c for c in routes_doc.get("carried") or [] if isinstance(c, dict) and c.get("route") == SCOUT), None)
    if found is None:
        return _entry(lane, "no_scout")
    prints = found.get("fingerprints")
    recorded = ",".join(sorted(str(v) for v in prints.values())) if isinstance(prints, dict) else ""
    if found.get("verdict") == BLOCK:
        return _entry(lane, "scout_block", recorded)
    return None


def decide(
    routes_doc: dict[str, Any],
    resolution: dict[str, Any],
    inputs: dict[str, dict[str, str | None]] | None,
    main_root: Path,
    repo: str,
    token: str | None,
) -> tuple[list[str], list[dict[str, str]]]:
    """(routes, rescout_blocked): the routes with a blocked critic removed, and one entry for it."""
    routes = list(routes_doc.get("routes") or [])
    if CRITIC not in routes:
        return routes, []
    lane = _lane(main_root)
    blocked: dict[str, str] | None
    if lane is None or len(routes_doc.get("plan_paths") or []) != 1:
        blocked = _entry(lane or "unknown", UNREADABLE)
    elif lane == IN_SESSION:
        blocked = _in_session(lane, routes_doc, resolution, inputs, main_root, repo, token)
    else:
        blocked = _actions(lane, routes_doc)
    if blocked is None:
        return routes, []
    return [r for r in routes if r != CRITIC], [blocked]
