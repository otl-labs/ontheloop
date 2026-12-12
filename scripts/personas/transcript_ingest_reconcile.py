"""After-merge reconcile of the persona transcript ingest over one closed window (rec-6170, Decision 298 cl.5).

Denominator: GitHub's listing of main's admitted persona-verdict runs in [T0, T1). Per-run and per-route tokens come from
the persona-telemetry-send.yml job logs. Exit 1 on a failing class, too_early or a failed read. Prints fixed tokens, counts
and run ids only (Decision 290 cl.2).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta

from scripts.personas import telemetry_send as ts
from scripts.personas import telemetry_send_reconcile as base
from scripts.personas.telemetry_send_cursor import _parse, _stamp
from scripts.personas.transcript_ingest_cursor import CURABLE, DELIVERED, PENDING, RUN_FINAL, route_rank

END = re.compile(r"end run=(\d+) attempt=\d+ job=(\S+) route=(\S+) outcome=([a-z_]+)")
ACCOUNT = re.compile(r"account run=(\d+) attempt=\d+ outcome=([a-z_]+) staged=\d+")
SETTLE = timedelta(hours=1)
MAPPED = {
    "foreign": "foreign_listed",
    "no_upload": "delivered_nothing",
    "upload_failed": "loss_rec_6128",
    "no_artifact": "loss_rec_5785",
    "pre_capture": "pre_capture",
    "baselined_pre_capture": "pre_capture",
}
REPORTED = (
    "delivered delivered_nothing pre_capture red loss_rec_6128 loss_rec_5785 held_at_close deferred_at_close "
    "foreign_listed unaccounted"
).split()
FAILING = ("held_at_close", "deferred_at_close", "foreign_listed", "unaccounted")


def sweep_logs(repo: str, token: str, t0: datetime) -> tuple[list[str], datetime | None]:
    since = _stamp(t0 - timedelta(hours=1))
    path = f"/repos/{repo}/actions/workflows/{base.SEND_WORKFLOW}/runs?branch=main&created=>={since}"
    sweeps = sorted(
        (r for r in base._collect(path, "workflow_runs", token) if r.get("status") == "completed"),
        key=lambda r: str(r.get("created_at")),
    )
    logs: list[str] = []
    for sweep in sweeps:
        jobs = base._collect(f"/repos/{repo}/actions/runs/{int(sweep['id'])}/jobs?filter=all", "jobs", token)
        for job in sorted(jobs, key=lambda j: str(j.get("started_at"))):
            logs.append(base._job_log(repo, token, job["id"]))
    return logs, (_parse(sweeps[-1].get("created_at")) if sweeps else None)


def newest_updated(repo: str, token: str, t0: datetime, t1: datetime) -> datetime | None:
    repo_id = base._get(f"/repos/{repo}", token).get("id")
    query = f"created={_stamp(t0)}..{_stamp(t1)}"
    runs = base._collect(f"/repos/{repo}/actions/workflows/{ts.WORKFLOW}/runs?{query}", "workflow_runs", token)
    stamps = []
    for run in runs:
        if run.get("status") != "completed":
            continue
        try:
            ok = run["repository"]["id"] == repo_id == run["head_repository"]["id"] and (
                run["head_branch"],
                run["path"],
                run["event"],
            ) == ("main", ts.WORKFLOW_PATH, "workflow_run")
        except (KeyError, TypeError):
            continue
        updated = _parse(run.get("updated_at"))
        if ok and updated is not None:
            stamps.append(updated)
    return max(stamps, default=None)


def read_tokens(logs: list[str]) -> tuple[dict[str, str], dict[str, dict[tuple[str, str], str]]]:
    """(best run-level account token, best token per route) over every log line, by rank rather than by order."""
    runs: dict[str, str] = {}
    routes: dict[str, dict[tuple[str, str], str]] = {}
    for text in logs:
        for rid, outcome in ACCOUNT.findall(text):
            if runs.get(rid) in RUN_FINAL and outcome not in RUN_FINAL:
                continue
            runs[rid] = outcome
        for rid, job, route, outcome in END.findall(text):
            seen = routes.setdefault(rid, {})
            old = seen.get((job, route))
            if old is None or route_rank(outcome) >= route_rank(old):
                seen[(job, route)] = outcome
    return runs, routes


def classify(
    listed: set[str], runs: dict[str, str], routes: dict[str, dict[tuple[str, str], str]]
) -> tuple[Counter[str], list[str]]:
    counts: Counter[str] = Counter()
    unaccounted: list[str] = []
    for rid in sorted(listed, key=int):
        account = runs.get(rid)
        tokens = list(routes.get(rid, {}).values())
        if account in MAPPED:
            cls = MAPPED[account]
        elif account is None and not tokens:
            cls = "unaccounted"
            unaccounted.append(rid)
        elif account in ("red", "unreadable", "account_late", "expired_unseen", "baselined_capture_era"):
            cls = "red"
        elif any(t not in DELIVERED and t not in CURABLE and t not in PENDING for t in tokens) or any(
            t in CURABLE for t in tokens
        ):
            cls = "red"
        elif any(t in ("held", "incomplete") for t in tokens) or account == "held":
            cls = "held_at_close"
        elif any(t in PENDING for t in tokens) or account in (None, "deferred_run"):
            cls = "deferred_at_close"
        else:
            cls = "delivered"
        counts[cls] += 1
    return counts, unaccounted


def reconcile(repo: str, token: str, t0: datetime, t1: datetime) -> int:
    try:
        listed = base.listed_runs(repo, token, t0, t1)
        logs, newest_sweep = sweep_logs(repo, token, t0)
        newest_run = newest_updated(repo, token, t0, t1)
    except base.ReadFailed:
        print("PERSONA_TRANSCRIPT_RECONCILE error=read_failed")
        return 1
    if newest_run is not None and (newest_sweep is None or newest_sweep - newest_run < SETTLE):
        print("PERSONA_TRANSCRIPT_RECONCILE error=too_early")
        return 1
    runs, routes = read_tokens(logs)
    counts, unaccounted = classify(listed, runs, routes)
    body = " ".join(f"{name}={counts[name]}" for name in REPORTED)
    print(f"PERSONA_TRANSCRIPT_RECONCILE window={_stamp(t0)}..{_stamp(t1)} listed={len(listed)} {body}")
    for rid in unaccounted:
        print(f"unaccounted run={rid}")
    return 1 if any(counts[name] for name in FAILING) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="transcript_ingest_reconcile")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--from", dest="t0", required=True)
    parser.add_argument("--to", dest="t1", required=True)
    args = parser.parse_args(argv)
    t0, t1, token = _parse(args.t0), _parse(args.t1), os.environ.get("GH_TOKEN", "")
    if t0 is None or t1 is None or not token or t1 <= t0:
        print("PERSONA_TRANSCRIPT_RECONCILE error=bad_input")
        return 1
    try:
        return reconcile(args.repo, token, t0, t1)
    except Exception as exc:  # noqa: BLE001 -- a fixed class token, never a traceback or message
        print(f"PERSONA_TRANSCRIPT_RECONCILE error={type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
