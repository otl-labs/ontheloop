"""Read-only soak audit of persona-verdict-gate over real pull request heads (rec-6356, step 5 of its plan).

Run from a session on main: gh api with repository-scoped paths only. The population comes from outside the chain (the
pulls and commits APIs), so a head the chain never posted on still counts as missing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.paths import roots
from scripts.personas import gate_check, route
from scripts.session import merge_checks

REPO = "otl-labs/ontheloop"
PAGE = 100
FILE_CAP = 3000
WORKFLOW = "persona-verdict.yml"
DEPENDABOT = "dependabot[bot]"
CONFIG = Path(roots.CONTRACT_REL)


class ReadError(RuntimeError):
    pass


def api(path: str) -> Any:
    done = subprocess.run(  # noqa: S603 - fixed argv, repository-scoped path
        ["gh", "api", "-X", "GET", path], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if done.returncode != 0:
        raise ReadError(f"gh api {path} failed")
    try:
        return json.loads(done.stdout)
    except ValueError as exc:
        raise ReadError(f"gh api {path} returned no JSON") from exc


def _paged(path: str, key: str | None, stop: Any = None) -> list[dict[str, Any]]:
    joiner = "&" if "?" in path else "?"
    out: list[dict[str, Any]] = []
    page = 1
    while True:
        data = api(f"{path}{joiner}per_page={PAGE}&page={page}")
        batch = data.get(key) if key and isinstance(data, dict) else data
        if not isinstance(batch, list):
            raise ReadError(f"{path} returned no list")
        out.extend(b for b in batch if isinstance(b, dict))
        if len(batch) < PAGE or (stop is not None and stop(batch)):
            return out
        page += 1


def _check_runs(sha: str) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    page = 1
    while True:
        data = api(f"/repos/{REPO}/commits/{sha}/check-runs?filter=all&per_page={PAGE}&page={page}")
        batch = data.get("check_runs") if isinstance(data, dict) else None
        total = data.get("total_count") if isinstance(data, dict) else None
        if not isinstance(batch, list) or not isinstance(total, int):
            raise ReadError(f"check-runs for {sha} unreadable")
        runs.extend(b for b in batch if isinstance(b, dict))
        if len(runs) >= total:
            return runs
        if not batch:
            raise ReadError(f"check-runs for {sha} short of total_count")
        page += 1


def _time(value: Any) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)


def _class(number: int) -> str:
    files = _paged(f"/repos/{REPO}/pulls/{number}/files", None)
    if len(files) >= FILE_CAP:
        return "code"
    klass = merge_checks.pr_class({str(f.get("filename")) for f in files})
    return "mixed" if klass == "code" and route.plan_files(files) else klass


def _state(pull: dict[str, Any], gate: dict[str, Any] | None, titled: list[dict[str, Any]], runs: list[dict[str, Any]]) -> str:
    if gate is not None:
        return "delivered"
    if any(r.get("status") != "completed" for r in titled):
        return "pending"
    newest = max(titled, key=lambda r: str(r.get("created_at"))) if titled else None
    if newest is not None and newest.get("conclusion") == "failure":
        return "red"
    closed_at = pull.get("closed_at")
    if (
        newest is not None
        and closed_at
        and pull.get("state") == "closed"
        and _time(closed_at) < _time(newest.get("updated_at"))
    ):
        return "closed"
    if any(r.get("status") != "completed" for r in runs):
        return "pending"
    return "missing"


def _consistent(gate: dict[str, Any] | None, runs: list[dict[str, Any]], sha: str, app: int) -> str:
    if gate is None:
        return "n/a"
    parsed = gate_check.parse((gate.get("output") or {}).get("summary"))
    if parsed is None:
        return "no"
    outcome = gate_check.conclude(parsed, runs, True, sha, app)
    return "yes" if outcome is not None and outcome[0] == gate.get("conclusion") else "no"


def _done_by(run: dict[str, Any], sha: str, app: int, landed: datetime) -> bool:
    return (
        (run.get("app") or {}).get("id") == app
        and run.get("head_sha") == sha
        and run.get("status") == "completed"
        and bool(run.get("completed_at"))
        and _time(run.get("completed_at")) <= landed
    )


def _early(sha: str, runs: list[dict[str, Any]], app: int, landed: datetime) -> str | None:
    """Why the head was merged before its wait ended, or None."""
    done = [r for r in runs if _done_by(r, sha, app, landed)]
    gates = [r for r in done if r.get("name") == gate_check.CHECK_NAME and r.get("conclusion") == "success"]
    if not gates:
        return "no_green_gate"
    parsed = gate_check.parse((max(gates, key=merge_checks._newest_key).get("output") or {}).get("summary"))
    if parsed is None:
        return "gate_unreadable"
    finished = {r.get("name") for r in done}
    routed = (*parsed["applicable"], *parsed.get("awaited", []))
    late = sorted(p for p in routed if merge_checks.persona_check_name(p) not in finished)
    return "unfinished:" + ",".join(late) if late else None


def merges(pulls: list[dict[str, Any]], since: datetime, until: datetime, app: int, agent: int) -> list[str]:
    """One merged_early line per pull request merged in the window before its wait ended, then the counts."""
    lines: list[str] = []
    early = {"agent": 0, "other": 0}
    merged = 0
    for pull in pulls:
        if not pull.get("merged_at") or not since <= _time(pull["merged_at"]) <= until:
            continue
        merged += 1
        sha = str(pull["head"]["sha"])
        reason = _early(sha, _check_runs(sha), app, _time(pull["merged_at"]))
        if reason is None:
            continue
        by = api(f"/repos/{REPO}/pulls/{pull['number']}").get("merged_by") or {}
        who = "agent" if by.get("id") == agent else "other"
        early[who] += 1
        lines.append(f"merged_early pr={pull['number']} head={sha} by={by.get('login')} who={who} reason={reason}")
    lines.append(f"merged_early agent={early['agent']} other={early['other']} merged={merged}")
    return lines


def audit(since: datetime, until: datetime, app: int, agent: int | None = None) -> list[str]:
    pulls = _paged(
        f"/repos/{REPO}/pulls?state=all&base=main&sort=updated&direction=desc",
        None,
        lambda batch: _time(batch[-1].get("updated_at")) < since,
    )
    workflow_runs = _paged(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?created=%3E%3D{since:%Y-%m-%d}", "workflow_runs")
    lines: list[str] = []
    counts = dict.fromkeys(("delivered", "red", "pending", "closed", "missing"), 0)
    classes = dict.fromkeys(("plan", "code", "mixed", "dependabot", "failure"), 0)
    inconsistent = heads = 0
    for pull in pulls:
        if _time(pull.get("updated_at")) < since:
            continue
        sha = str(pull["head"]["sha"])
        commit = api(f"/repos/{REPO}/commits/{sha}")
        dated = _time(((commit.get("commit") or {}).get("committer") or {}).get("date"))
        if not since <= dated <= until:
            continue
        heads += 1
        runs = _check_runs(sha)
        mine = [r for r in runs if r.get("name") == gate_check.CHECK_NAME and (r.get("app") or {}).get("id") == app]
        gate = max(mine, key=merge_checks._newest_key) if mine else None
        titled = [r for r in workflow_runs if sha in str(r.get("display_title"))]
        state = _state(pull, gate, titled, runs)
        klass = _class(int(pull["number"]))
        author = str((pull.get("user") or {}).get("login"))
        consistent = _consistent(gate, runs, sha, app)
        counts[state] += 1
        classes[klass] += 1
        classes["dependabot"] += author == DEPENDABOT
        classes["failure"] += gate is not None and gate.get("conclusion") == "failure"
        inconsistent += consistent == "no"
        shown = gate.get("conclusion") if gate else "absent"
        lines.append(
            f"pr={pull['number']} head={sha} author={author} class={klass} state={state} gate={shown} consistent={consistent}"
        )
    lines.append(f"heads={heads} " + " ".join(f"{k}={v}" for k, v in counts.items()) + f" inconsistent={inconsistent}")
    lines.append("classes " + " ".join(f"{k}={v}" for k, v in classes.items()))
    if agent is not None:
        lines.extend(merges(pulls, since, until, app, agent))
    return lines


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gate_audit")
    parser.add_argument("--since", required=True)
    parser.add_argument("--until", required=True)
    parser.add_argument("--merges", action="store_true")
    args = parser.parse_args(argv)
    try:
        text = CONFIG.read_text(encoding="utf-8")
        app = merge_checks.verdict_app_id(text)
        if not isinstance(app, int) or isinstance(app, bool):
            raise ReadError("no verdict App id in the checkout's configuration")
        agent: int | None = None
        if args.merges:
            row = merge_checks.positive_int_row(text, merge_checks.AGENT_USER_ROW)
            if not isinstance(row, int):
                raise ReadError("no agent user id in the checkout's configuration")
            agent = row
        print("\n".join(audit(_time(args.since), _time(args.until), app, agent)))
    except (ReadError, OSError, ValueError) as exc:
        print(f"gate_audit FAIL {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
