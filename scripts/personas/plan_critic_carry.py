"""The plan_critic verdict carry (rec-6254): a PROCEED covers a later head while nothing the critic was given changed.

Runs in prepare after the scout coupling let the critic through. The key hashes the parsed plan without its plan-critique
gate rounds (the critic reads the other rounds), the approved-text sidecar, every scope file as main holds it, the
scout-input fingerprint, plan_input.main_context and the persona image digest. Only a standing PROCEED is carried; every
doubt runs the critic.
Kept out of rescout.py, which is a watched path of the decision_scout calibration row.
"""

from __future__ import annotations

import hashlib
import json
import urllib.parse
from pathlib import Path
from typing import Any

import yaml

from ontheloop.paths import role_rel
from scripts.personas import critique_coupling, execute, override, rescout, resolve_pr, route
from scripts.session import merge_checks

CARRIED = "PROCEED"
KEY_VERSION = 1
SKIPPED_GATE = "plan-critique"
BASIS = "The plan, its approved text and the critic's inputs on main are"


def _digest(root: Path, rel: str) -> str | None:
    path = root / rel
    if not path.resolve().is_relative_to(root.resolve()):
        raise rescout.Unreadable("a scope path leaves the tree")
    if path.is_dir():
        raise rescout.Unreadable("a directory scope row cannot be keyed")
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def keys(inputs: dict[str, dict[str, str | None]], main_root: Path) -> dict[str, str]:
    """{plan path: "v1:<sha256>"} over what the critic is given; raises when an input cannot be read."""
    from scripts.personas import plan_input  # noqa: PLC0415 - plan_input imports route, which imports this module

    scout = rescout.fingerprints(inputs, main_root, [])
    image = yaml.safe_load((main_root / role_rel("persona_image", execute.trusted_project())).read_text(encoding="utf-8"))[
        "digest"
    ]
    out: dict[str, str] = {}
    for path, item in inputs.items():
        plan = route.parse_plan(item["plan"])
        if plan is None or not image:
            raise rescout.Unreadable(f"{path} has no readable plan or image pin")
        rounds = plan.get("gate_rounds") or []
        kept = [r for r in rounds if not (isinstance(r, dict) and r.get("gate") == SKIPPED_GATE)]
        payload = {
            "plan": {**plan, "gate_rounds": kept},
            "sidecar": item.get("sidecar"),
            "scope": {row["file"]: _digest(main_root, row["file"]) for row in plan["scope"]},
            "scout": scout[path],
            "context": plan_input.main_context(main_root, plan),
            "image": image,
        }
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        out[path] = f"v{KEY_VERSION}:{hashlib.sha256(blob.encode('utf-8')).hexdigest()}"
    return out


def _source(repo: str, token: str | None, number: int, head_sha: str) -> dict[str, Any] | None:
    """The input record of the newest earlier head's critic check when that head's standing check is a success."""
    app = override.app_id()
    shas = rescout._commits(repo, token, number)  # noqa: SLF001 - the one PR commit listing
    if not shas or shas[0] != head_sha:
        return None
    name = merge_checks.persona_check_name(critique_coupling.CRITIC)
    for sha in shas[1 : rescout.SCAN_COMMITS]:
        query = f"check_name={urllib.parse.quote(name, safe='')}&filter=all&per_page=100"
        listed = resolve_pr.get_json(f"/repos/{repo}/commits/{sha}/check-runs?{query}", token)
        if listed["total_count"] > len(listed["check_runs"]):
            return None
        mine = [r for r in listed["check_runs"] if r.get("name") == name and (r.get("app") or {}).get("id") == app]
        if not mine:
            continue
        run = merge_checks.standing(mine)
        if run is None or run.get("status") != "completed" or run.get("conclusion") != "success":
            return None
        output = run.get("output")
        rec = rescout.parse_input(str(output.get("text") or "") if isinstance(output, dict) else "")
        if rec is None or (rec["route"], rec["head_sha"], rec["verdict"]) != (critique_coupling.CRITIC, sha, CARRIED):
            return None
        return {**rec, "check_run_id": run["id"]}
    return None


def decide(
    routes: list[str],
    plan_paths: list[str],
    resolution: dict[str, Any],
    inputs: dict[str, dict[str, str | None]] | None,
    main_root: Path,
    repo: str,
    token: str | None,
) -> tuple[list[str], list[dict[str, Any]], dict[str, str] | None]:
    """(routes, carried entries, the critic's keys): the critic leaves routes only on a PROCEED with equal keys."""
    if critique_coupling.CRITIC not in routes or not resolution.get("allowlisted") or len(plan_paths) != 1:
        return routes, [], None
    head = str(resolution["head_sha"])
    found: dict[str, str] | None = None
    try:
        found = keys(inputs or rescout.head_inputs(repo, token, head, plan_paths), main_root)
        rec = _source(repo, token, int(resolution["number"]), head)
    except Exception:  # noqa: BLE001 - any fault runs the critic
        return routes, [], found
    if rec is None or rec["fingerprints"] != found:
        return routes, [], found
    entry = {
        "route": critique_coupling.CRITIC,
        "verdict": CARRIED,
        "blocking_ids": [],
        "titles": {},
        "cites": [],
        "fingerprints": found,
        "from_head": rec["carried_from"] or rec["head_sha"],
        "from_check_run_id": rec["check_run_id"],
        "basis": BASIS,
    }
    return [r for r in routes if r != critique_coupling.CRITIC], [entry], found


def fresh_input(routes_doc: dict[str, Any], route_id: str, head_sha: str, out: dict[str, Any], run_id: str) -> str | None:
    """The input line of a fresh critic check from the keys prepare computed, else None."""
    found = routes_doc.get("critic_keys")
    if route_id != critique_coupling.CRITIC or not isinstance(found, dict) or not found:
        return None
    return rescout.render_input(route_id, head_sha, str(out.get("verdict")), [], found, run_id, None)


def input_line(
    root: Path, work: Path, routes_doc: dict[str, Any], route_id: str, head_sha: str, out: dict[str, Any], run_id: str
) -> str | None:
    """The input line of a fresh check: the scout's from rescout, else the critic's from prepare's keys."""
    return rescout.fresh_input(root, work, route_id, head_sha, out, run_id) or fresh_input(
        routes_doc, route_id, head_sha, out, run_id
    )
