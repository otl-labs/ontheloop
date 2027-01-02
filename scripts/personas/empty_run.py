"""Whether a persona-verdict run has nothing to judge and nothing new to post, so its later jobs can be skipped (rec-7675).

It adds no rule of its own: the gate's conclusion comes from gate_check.head_runs and gate_check.conclude, the two
functions the post job uses. Any doubt answers False, which runs the later jobs.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.personas import gate_check, override, resolve_pr
from scripts.session import merge_checks

PR_EVENTS = ("pull_request", "pull_request_target")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _gate_has_nothing_new(prepared: Path, run: dict[str, Any], repo: str, token: str | None) -> bool:
    resolution = _read(prepared / "resolution.json")
    if not (prepared / gate_check.GATE_FILE).exists():
        # the post job works out no gate without this file
        trusted = resolve_pr.is_trusted_plan(run) and bool(resolution.get("resolved"))
        return trusted or (bool(run.get("event")) and run.get("event") not in PR_EVENTS)
    head_sha = str(resolution["head_sha"])
    gate = gate_check.judged(_read(prepared / gate_check.GATE_FILE), repo, token, head_sha)
    app_id = override.app_id()
    runs, complete = gate_check.head_runs(repo, token, head_sha)
    if not complete:
        return False
    outcome = gate_check.conclude(gate, runs, complete, head_sha, app_id)
    if outcome is None:
        return True
    posted = [
        r
        for r in runs
        if r.get("name") == gate_check.CHECK_NAME
        and (r.get("app") or {}).get("id") == app_id
        and r.get("head_sha") == head_sha
    ]
    if not posted:
        return False
    newest = max(posted, key=merge_checks._newest_key)
    output = newest.get("output") or {}
    return outcome == (newest.get("conclusion"), output.get("title"), output.get("summary"))


def nothing_to_post(work: Path, event: dict[str, Any], repo: str, token: str | None) -> bool:
    """True when the post job would post nothing new for the files the route step wrote under work/prepared."""
    try:
        run = event.get("workflow_run")
        run = run if isinstance(run, dict) else {}
        if run.get("path") == resolve_pr.OVERRIDE_WORKFLOW:
            return False
        prepared = work / "prepared"
        routed = _read(prepared / "routes.json")
        if routed.get("routes") or routed.get("carried") or routed.get("rescout_blocked"):
            return False
        return _gate_has_nothing_new(prepared, run, repo, token) and not resolve_pr.FAILED_READS
    except Exception as exc:  # noqa: BLE001 - doubt runs the later jobs
        print(f"PERSONA-VERDICT note nothing-to-post not decided: {type(exc).__name__}")
        return False
