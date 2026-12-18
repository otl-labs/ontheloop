#!/usr/bin/env python3
"""Batch vehicle resolver for ci.yml's main-validate (Decision 254 cl.1, rec-5501; docs/contracts/full-tier-range.yaml).

resolve: first step of main-validate; records the batch's prev/range and the alarm inputs, exports FULL_TIER_PREV.
check: the alarm recs' acceptance commands (read the GitHub API). observe: read-only measure of the live group.
Stdlib plus scripts.ci and scripts.ci_rca.range_context only, so it runs on the runner's python3 before setup-python.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from scripts.ci import last_green as lg
from scripts.ci import push_scope
from scripts.ci.deploy_gate import FULL_TIER_JOB, FULL_TIER_STEP, GateError, Git, GithubApi
from scripts.ci_rca import range_context

GROUP = "main-pipeline"
RECORD_ARTIFACT = "full-tier-range"
RECORD_ENV = "FULL_TIER_RANGE_RECORD"
ALARM_SOURCE = "full_tier_batch_alarm"
ALARM_CLASSES = ("batch_aborted", "last_green_stale")
STALE_AFTER_S = 21600
RECORD_FIELDS = (
    "head",
    "prev",
    "range_status",
    "commits",
    "prs",
    "last_green",
    "aborted",
    "oldest_uncovered",
    "oldest_uncovered_age_s",
    "alarm_fields",
)
NOTICE_TITLE = "full-tier-range"
RANGE_STEP = "Resolve batch range"
ALARM_STEP = "File batch alarms"
CLOSURE_JOB = "trailer-closure"
_ABORTED = ("timed_out", "cancelled")
_LIVE = ("in_progress", "completed")


def _aborted_commit(api: Any, sha: str) -> bool:
    for event in lg.EVENTS:
        for run in lg._runs(api, sha, event):
            job = lg._latest_job(api, run)
            step = lg._step(job, FULL_TIER_STEP) if job else None
            if (
                job
                and step
                and step.get("status") in _LIVE
                and step.get("conclusion") != "skipped"
                and (job.get("conclusion") in _ABORTED or step.get("conclusion") in _ABORTED)
            ):
                return True
    return False


def oldest_uncovered(git: Git, last_green: Optional[str], head: str, now: float) -> tuple[Optional[str], Optional[float]]:
    """Oldest first-parent commit after last_green whose own diff is not plans-only (Decision 254 cl.4), and its age."""
    if last_green is None:
        return None, None
    for sha in git.out("rev-list", "--first-parent", "--reverse", f"{last_green}..{head}").split():
        plans_only, _ = push_scope.classify(f"{sha}^", sha, "false", git.cwd)
        if not plans_only:
            return sha, now - float(git.out("show", "-s", "--format=%ct", sha))
    return None, None


def resolve(api: Any, git: Git, head: str, now: float) -> dict[str, Any]:
    rng = range_context.compute_range(api, git, head, range_context.CI_SLUG)
    record: dict[str, Any] = {
        **rng,
        "last_green": None,
        "aborted": [],
        "oldest_uncovered": None,
        "oldest_uncovered_age_s": None,
        "alarm_fields": "readable",
    }
    try:
        green = lg.last_green_sha(api, git, ref=head)
        aborted = [sha for sha in rng["commits"] if sha != head and _aborted_commit(api, sha)]
        oldest, age = oldest_uncovered(git, green, head, now)
        record.update(last_green=green, aborted=aborted, oldest_uncovered=oldest, oldest_uncovered_age_s=age)
    except Exception as exc:  # noqa: BLE001 - an alarm input never reds main (push_scope.py precedent)
        record["alarm_fields"] = "unreadable"
        print(f"::warning title={NOTICE_TITLE}::alarm fields unreadable: {type(exc).__name__}")
    return {key: record[key] for key in RECORD_FIELDS}


def _append(var: str, lines: dict[str, str]) -> None:
    target = os.environ.get(var)
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.writelines(f"{k}={v}\n" for k, v in lines.items())


def cmd_resolve(args: argparse.Namespace, api: Any = None, git: Optional[Git] = None) -> int:
    git = git or Git()
    api = api or GithubApi()
    head = os.environ.get("GITHUB_SHA") or git.out("rev-parse", "HEAD")
    record = resolve(api, git, head, time.time())
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    status, prev = record["range_status"], record["prev"]
    _append(
        "GITHUB_OUTPUT", {"head": head, "range_status": status, "prev": prev or "", "last_green": record["last_green"] or ""}
    )
    if status == "unresolved":
        print(f"::error title={NOTICE_TITLE}::range_status=unresolved; no prev and no last-green ref (never HEAD~1)")
        return 1
    _append("GITHUB_ENV", {"FULL_TIER_PREV": str(prev), "FULL_TIER_LAST_GREEN": record["last_green"] or ""})
    print(f"::notice title={NOTICE_TITLE}::range_status={status} prev={prev} commits={len(record['commits'])}")
    return 0


def cmd_check(args: argparse.Namespace, api: Any = None, git: Optional[Git] = None) -> int:
    git = git or Git()
    api = api or GithubApi()
    try:
        if args.assert_covered:
            ok = lg.covered(api, git, args.assert_covered)
            print(f"check=covered sha={args.assert_covered} covered={ok}")
            return 0 if ok else 1
        green = lg.last_green_sha(api, git)
        oldest, age = oldest_uncovered(git, green, "origin/main", time.time())
    except GateError as exc:
        print(f"check=error {exc}")
        return 1
    if green is None:
        print("check=stale no last-green ref in the first 50 commits")
        return 1
    fresh = oldest is None or (age or 0) <= float(args.assert_fresh) * 3600
    print(f"check=fresh last_green={green} oldest_uncovered={oldest} age_s={age} fresh={fresh}")
    return 0 if fresh else 1


def _pages(api: Any, path: str, key: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for page in range(1, 40):
        batch = api.get(f"{path}&per_page=100&page={page}").get(key, [])
        out += batch
        if len(batch) < 100:
            break
    return out


def _ts(value: Optional[str]) -> Optional[float]:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() if value else None


def _attempt1_job(api: Any, run: dict[str, Any]) -> Optional[dict[str, Any]]:
    if int(run.get("run_attempt") or 1) == 1:
        path = f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100"
    else:
        path = f"actions/runs/{run['id']}/attempts/1/jobs?per_page=100"
    jobs = api.get(path).get("jobs", [])
    return next((j for j in jobs if j.get("name") == FULL_TIER_JOB), None)


def _kind(job: Optional[dict[str, Any]]) -> str:
    """batched_out, plans_only, aborted, started or none for an attempt-1 main-validate job."""
    if job is None:
        return "none"
    step = lg._step(job, FULL_TIER_STEP)
    if job.get("conclusion") == "cancelled" and not job.get("runner_id"):
        return "batched_out"
    if step is None:
        return "none"
    if step.get("conclusion") == "skipped":
        return "plans_only"
    if step.get("status") not in _LIVE:
        return "none"
    return "aborted" if job.get("conclusion") in _ABORTED or step.get("conclusion") in _ABORTED else "started"


def _notice(api: Any, job_id: int) -> dict[str, str]:
    notes = api.get(f"check-runs/{job_id}/annotations?per_page=100")
    for note in notes if isinstance(notes, list) else []:
        if NOTICE_TITLE in str(note.get("title", "")) + str(note.get("message", "")):
            return dict(re.findall(r"(\w+)=(\S+)", str(note.get("message", ""))))
    return {}


def _max_overlap(spans: list[tuple[float, float]]) -> int:
    events = sorted([(s, 1) for s, _ in spans] + [(e, -1) for _, e in spans], key=lambda x: (x[0], x[1]))
    live = best = 0
    for _, delta in events:
        live += delta
        best = max(best, live)
    return best


def _minutes(start: Optional[str], end: Optional[str]) -> float:
    a, b = _ts(start), _ts(end)
    return (b - a) / 60 if a is not None and b is not None else 0.0


def _window_runs(api: Any, since: str, until: str) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode({"event": "push", "branch": "main", "created": f"{since}..{until}"})
    runs = _pages(api, f"actions/workflows/ci.yml/runs?{query}", "workflow_runs")
    return sorted(runs, key=lambda r: str(r.get("created_at", "")))


def cmd_observe(args: argparse.Namespace, api: Any = None, git: Optional[Git] = None) -> int:
    api = api or GithubApi()
    until = args.until or datetime.now().astimezone().isoformat()
    try:
        if args.first:
            return _observe_first(api, _window_runs(api, args.since, until))
        return _observe_window(api, _window_runs(api, args.since, until), args)
    except GateError as exc:
        print(f"observe=error {exc}")
        return 1


def _observe_window(api: Any, runs: list[dict[str, Any]], args: argparse.Namespace) -> int:
    counts = {"started": 0, "plans_only": 0, "aborted": 0, "batched_out": 0, "none": 0}
    spans: list[tuple[float, float]] = []
    started: list[dict[str, Any]] = []
    runner_min = 0.0
    for run in runs:
        job = _attempt1_job(api, run)
        kind = _kind(job)
        counts[kind] += 1
        if job and job.get("runner_id") and job.get("started_at"):
            end = _ts(job.get("completed_at")) or time.time()
            spans.append((_ts(job["started_at"]) or end, end))
            runner_min += _minutes(job.get("started_at"), job.get("completed_at"))
        if kind == "started" and job:
            note = _notice(api, job["id"])
            step = lg._step(job, FULL_TIER_STEP) or {}
            started.append(
                {
                    "run": run["id"],
                    "head": run.get("head_sha"),
                    "note": note,
                    "commits": int(note.get("commits", 1)),
                    "conclusion": step.get("conclusion"),
                    "minutes": _minutes(step.get("started_at"), step.get("completed_at")),
                }
            )
    chain_ok, overlap = True, _max_overlap(spans)
    for prior, run in zip(started, started[1:]):
        if run["note"].get("prev") != prior["head"] and not args.baseline:
            chain_ok = False
            print(f"chain_break run={run['run']} recorded_prev={run['note'].get('prev')} expected={prior['head']}")
    merges = len(runs)
    print(f"window since={args.since} runs={merges} baseline={args.baseline}")
    print(f"started={counts['started']} plans_only_runs={counts['plans_only']} aborted_runs={counts['aborted']}")
    print(f"batched_out={counts['batched_out']} max_overlap={overlap} prev_chain_ok={chain_ok} merges={merges}")
    sizes = [s["commits"] for s in started]
    print(f"median_batch={statistics.median(sizes) if sizes else 0}")
    print(f"runner_minutes_per_merge={runner_min / merges if merges else 0:.2f}")
    for s in started:
        if s["commits"] > 1:
            print(f"multi_merge_run run={s['run']} commits={s['commits']} full_tier={s['conclusion']}")
            if s["conclusion"] != "success":
                print(f"multi_merge_non_success run={s['run']} full_tier={s['conclusion']}")
    for size in sorted(set(sizes)):
        mins = sorted(s["minutes"] for s in started if s["commits"] == size)
        print(f"full_tier_minutes commits={size} n={len(mins)} p50={statistics.median(mins):.1f} max={mins[-1]:.1f}")
    if args.baseline:
        if counts["started"] < 50:
            print(f"SHORTFALL started={counts['started']} is under the 50 the baseline needs")
        return 0
    return 0 if overlap <= 1 and chain_ok else 1


def _observe_first(api: Any, runs: list[dict[str, Any]]) -> int:
    for run in runs:
        job = _attempt1_job(api, run)
        if _kind(job) not in ("started", "aborted") or job is None:
            continue
        step = lg._step(job, RANGE_STEP) or {}
        note = _notice(api, job["id"])
        arts = api.get(f"actions/runs/{run['id']}/artifacts?per_page=100").get("artifacts", [])
        listed = any(a.get("name") == RECORD_ARTIFACT for a in arts)
        jobs = api.get(f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100").get("jobs", [])
        closure = next((j for j in jobs if j.get("name") == CLOSURE_JOB), None)
        alarm = (lg._step(closure, ALARM_STEP) if closure else None) or {}
        done = alarm.get("status") == "completed"
        print(
            f"first_run={run['id']} range_step={step.get('conclusion')} notice={note} "
            f"artifact_listed={listed} alarm_step={alarm.get('conclusion')}"
        )
        return 0 if step.get("conclusion") == "success" and listed and done else 1
    print("first_run=none-yet")
    return 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="batch_range")
    sub = parser.add_subparsers(dest="cmd", required=True)
    res = sub.add_parser("resolve")
    res.add_argument("--out", required=True)
    chk = sub.add_parser("check")
    group = chk.add_mutually_exclusive_group(required=True)
    group.add_argument("--assert-covered", metavar="SHA")
    group.add_argument("--assert-fresh", metavar="HOURS")
    obs = sub.add_parser("observe")
    obs.add_argument("--since", required=True)
    obs.add_argument("--until", default=None)
    obs.add_argument("--first", action="store_true")
    obs.add_argument("--baseline", action="store_true")
    args = parser.parse_args(argv)
    return {"resolve": cmd_resolve, "check": cmd_check, "observe": cmd_observe}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
