"""The persona-verdict-gate aggregate check: one author-blind conclusion over the actions-lane persona checks (rec-6356).

Ids and classes come from merge_checks only, so this module holds no persona-id string literal (executor-personas.yaml
landing_dirs rule). The name sits outside the persona-verdict/ prefix that findings_read and wake read as routes.
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ontheloop.paths import contract, roots
from scripts.personas import github_client
from scripts.session import merge_checks

CHECK_NAME = merge_checks.GATE_CHECK
GATE_FILE = "gate.json"
TO_POST = Path("to-post.json")
CONFIG = roots.CONTRACT_REL
PAGE = 100
# sorts after every real started_at, so the overlaid body outranks the runs read under merge_checks._newest_key
OVERLAY_STARTED = "9999-12-31T23:59:59Z"
_LINE = re.compile(r"^persona-gate applicable=(\S*)(?: awaited=(\S*))? refusal=(.*)$", re.MULTILINE)


def _refusal(base_text: str | None, head_text: str | None, touches: bool) -> str | None:
    if base_text is None:
        return "the base configuration is unreadable"
    base = merge_checks.verdict_sources(base_text)
    if isinstance(base, str):
        return base
    base_app = merge_checks.verdict_app_id(base_text)
    if isinstance(base_app, str):
        return base_app
    if not touches:
        return None
    if head_text is None:
        return "the head configuration is unreadable"
    head = merge_checks.verdict_sources(head_text)
    if isinstance(head, str):
        return head
    head_app = merge_checks.verdict_app_id(head_text)
    if isinstance(head_app, str):
        return head_app
    backs = merge_checks.switch_backs(base, head)
    if backs:
        return "the change switches back to in_session: " + ", ".join(backs)
    if merge_checks.app_id_changed(base_app, head_app):
        return "the change moves the verdict App id"
    off = merge_checks.runs_switched_off(base_text, head_text)
    if off:
        return "the change turns advisory_runs off (the operator merges it): " + ", ".join(off)
    return None


def inputs(
    base_text: str | None, head_text: str | None, changed: Iterable[str] | None, routes: Iterable[str]
) -> dict[str, Any]:
    """The gate's inputs: the applicable personas and a refusal reason (None when none). Never raises."""
    try:
        touches = changed is None or CONFIG in set(changed)
        refusal = _refusal(base_text, head_text, touches)
        applicable: list[str] = []
        awaited: list[str] = []
        if refusal is None and base_text is not None:
            base = merge_checks.verdict_sources(base_text)
            if isinstance(base, dict):
                routed = set(routes)
                applicable = sorted(p for p, v in base.items() if v == "actions" and p in routed)
                states = {
                    p: merge_checks.advisory_runs(base_text, p) for p, v in base.items() if v != "actions" and p in routed
                }
                awaited = sorted(p for p, (state, _) in states.items() if state == "enabled")
                bad = sorted(reason for state, reason in states.values() if state == "bad")
                refusal = "; ".join([*bad, "only an operator merge repairs a row on main"]) if bad else None
        return {"applicable": applicable, "refusal": refusal, **({"awaited": awaited} if awaited else {})}
    except Exception as exc:  # noqa: BLE001 - the gate refuses rather than raising
        return {"applicable": [], "refusal": f"the gate inputs failed: {type(exc).__name__}"}


def line(gate: dict[str, Any]) -> str:
    ids = ",".join(gate.get("applicable") or []) or "none"
    waits = f" awaited={','.join(gate['awaited'])}" if gate.get("awaited") else ""
    reason = gate.get("refusal")
    tail = " ".join(str(reason).split("\n")) if reason else "none"
    return f"persona-gate applicable={ids}{waits} refusal={tail}"


def parse(summary: str | None) -> dict[str, Any] | None:
    found = _LINE.findall(summary or "")
    if not found:
        return None
    ids, waits, reason = found[-1]
    awaited = {"awaited": waits.split(",")} if waits else {}
    return {**awaited, "applicable": [] if ids == "none" else ids.split(","), "refusal": None if reason == "none" else reason}


def _positive(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _runs_of(runs: Iterable[dict[str, Any]], persona: str, head_sha: str, app_id: int) -> list[dict[str, Any]]:
    name = merge_checks.persona_check_name(persona)
    return [
        r for r in runs if r.get("name") == name and (r.get("app") or {}).get("id") == app_id and r.get("head_sha") == head_sha
    ]


def _held_note(held: list[str]) -> str:
    ways = "a new commit does"
    if any(merge_checks.PERSONA_CLASSES.get(p) == "plan" for p in held):
        ways += ", or the operator's override where the persona has one"
    return f"\nAn earlier failing verdict on this head stands for {', '.join(held)}: a later run does not clear it; {ways}."


def conclude(
    gate: dict[str, Any], runs: list[dict[str, Any]], complete: bool, head_sha: str, app_id: Any
) -> tuple[str, str, str] | None:
    """(conclusion, title, summary) for the gate, or None when no conclusion can be drawn yet."""
    tail = line(gate)
    if gate.get("refusal"):
        return "failure", "persona gate refused", f"The gate refused: {gate['refusal']}\n\n{tail}"
    applicable = list(gate.get("applicable") or [])
    awaited = list(gate.get("awaited") or [])
    if not applicable and not awaited:
        return "success", "no persona applies", f"No actions-lane persona applies to this head.\n\n{tail}"
    if not complete or not _positive(app_id):
        return None
    mine = {p: _runs_of(runs, p, head_sha, app_id) for p in (*applicable, *awaited)}
    if any(not rs or max(rs, key=merge_checks._newest_key).get("status") != "completed" for rs in mine.values()):
        return None
    decides = {p: merge_checks.standing(mine[p]) or {} for p in applicable}
    bad = [p for p in applicable if decides[p].get("conclusion") != "success"]
    if bad:
        held = [p for p in bad if decides[p] is not max(mine[p], key=merge_checks._newest_key)]
        note = _held_note(held) if held else ""
        return "failure", "persona gate failed", f"Did not succeed: {', '.join(bad)}{note}\n\n{tail}"
    return "success", "persona gate passed", f"Every applicable persona succeeded: {', '.join(applicable)}\n\n{tail}"


def head_runs(repo: str, read_token: str | None, head_sha: str) -> tuple[list[dict[str, Any]], bool]:
    """Every check run on the head (filter=all); complete is False on a short or failed read."""
    runs: list[dict[str, Any]] = []
    page = 1
    while True:
        try:
            data = github_client.get_json(
                f"/repos/{repo}/commits/{head_sha}/check-runs?filter=all&per_page={PAGE}&page={page}", read_token
            )
        except RuntimeError:
            return runs, False
        batch = data.get("check_runs") if isinstance(data, dict) else None
        total = data.get("total_count") if isinstance(data, dict) else None
        if not isinstance(batch, list) or not isinstance(total, int):
            return runs, False
        runs.extend(r for r in batch if isinstance(r, dict))
        if len(runs) >= total:
            return runs, True
        if not batch:
            return runs, False
        page += 1


def _main_text() -> str | None:
    """The project configuration of the checkout run.py pins, main's in the workflow; None when unreadable."""
    try:
        return contract("project-configuration.yaml").read_text(encoding="utf-8")
    except (OSError, ValueError, roots.ProjectRootNotFound):
        return None


def judged(facts: dict[str, Any], repo: str, read_token: str | None, head_sha: str) -> dict[str, Any]:
    """The gate's inputs from the routing step's facts: the personas routed for the head and the paths it changes."""
    if facts.get("refusal"):
        return {"applicable": [], "refusal": str(facts["refusal"])}
    routes, changed = facts.get("routes"), facts.get("changed")
    if not isinstance(routes, list) or not isinstance(changed, list | None):
        return {"applicable": [], "refusal": "the routing facts are malformed"}
    head = github_client.raw_text(repo, CONFIG, head_sha, read_token) if changed is None or CONFIG in changed else None
    return inputs(_main_text(), head, changed, routes)


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def planned(work: Path, repo: str, read_token: str | None, bodies: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The gate's check body in post_verdict's body shape, or None. Reads only; never raises."""
    try:
        resolution = _read(work / "prepared" / "resolution.json")
        facts = _read(work / "prepared" / GATE_FILE)
        if not isinstance(resolution, dict) or not isinstance(facts, dict):
            return None
        head_sha = str(resolution.get("head_sha") or "")
        if not head_sha:
            return None
        app_id = merge_checks.verdict_app_id(_main_text() or "")
        if not _positive(app_id):
            return None
        gate = judged(facts, repo, read_token, head_sha)
        runs: list[dict[str, Any]] = []
        complete = True
        if not gate.get("refusal") and (gate.get("applicable") or gate.get("awaited")):
            runs, complete = head_runs(repo, read_token, head_sha)
            for body in bodies:
                runs.append(
                    {
                        "name": body.get("name"),
                        "app": {"id": app_id},
                        "head_sha": body.get("head_sha"),
                        "status": "completed",
                        "conclusion": body.get("conclusion"),
                        "started_at": OVERLAY_STARTED,
                        "output": {"title": body.get("title")},
                    }
                )
        outcome = conclude(gate, runs, complete, head_sha, app_id)
        if outcome is None:
            return None
        conclusion, title, summary = outcome
        return {
            "name": CHECK_NAME,
            "head_sha": head_sha,
            "conclusion": conclusion,
            "title": title,
            "summary": summary,
            "text": None,
        }
    except Exception:  # noqa: BLE001 - the persona bodies post as today
        return None


def added(doc: dict[str, Any], work: Path, repo: str, read_token: str | None) -> dict[str, Any]:
    """to-post.json's document with the gate's body last; a document that already holds one raises."""
    bodies = doc["bodies"]
    if any(body["name"] == CHECK_NAME for body in bodies):
        raise ValueError("to-post.json already holds the gate's check")
    gate = planned(work, repo, read_token, bodies)
    if gate is None:
        return doc
    return {"app_id": merge_checks.verdict_app_id(_main_text() or ""), "bodies": [*bodies, gate]}


def main(argv: list[str]) -> int:
    """Add the gate's body to the document the step before this one left; the posting step reads the result."""
    try:
        repo, read_token = os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN")
        before = len(github_client.FAILED_READS)
        doc = added(json.loads(TO_POST.read_text(encoding="utf-8")), Path.cwd(), repo, read_token)
        # a head read that failed, unlike a 404, says nothing about the change, so no gate is concluded from it
        if any(urllib.parse.quote(CONFIG) in url for url in github_client.FAILED_READS[before:]):
            raise RuntimeError("the head configuration read failed")
        TO_POST.write_text(json.dumps(doc), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - reported by class only
        print(f"PERSONA-VERDICT FAIL {type(exc).__name__}", flush=True)
        return 1
    print(f"PERSONA-VERDICT gate={next((b['conclusion'] for b in doc['bodies'] if b['name'] == CHECK_NAME), 'none')}")
    return 0
