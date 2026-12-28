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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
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
READERS = 8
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
    rng = range_context.compute_range(api, git, head, range_context.CI_SLUG, settled=True)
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
    for page in range(1, 11):
        batch = api.get(f"{path}&per_page=100&page={page}").get(key, [])
        out += batch
        if len(batch) < 100:
            return out
    raise GateError(f"GitHub lists at most 1000 results a query, and this one is full: {path}")


def _ts(value: Optional[str]) -> Optional[float]:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() if value else None


def _main_jobs(api: Any, run: dict[str, Any]) -> list[dict[str, Any]]:
    """The run's main-validate jobs with their notices, oldest attempt first, without the finished copy a partial re-run
    carries over."""
    last = int(run.get("run_attempt") or 1)
    found = []
    for attempt in range(1, last + 1):
        tail = "jobs?filter=latest&per_page=100" if last == 1 else f"attempts/{attempt}/jobs?per_page=100"
        jobs = api.get(f"actions/runs/{run['id']}/{tail}").get("jobs", [])
        job = next((j for j in jobs if j.get("name") == FULL_TIER_JOB), None)
        done, created = _ts((job or {}).get("completed_at")), _ts((job or {}).get("created_at"))
        if job and not (done and created and done < created):
            note = _notice(api, job["id"]) if _kind(job) == "started" else {}
            found.append({**job, "run_attempt": attempt, "note": note})
    return found


def _first_attempt(jobs: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    return next((j for j in jobs if j["run_attempt"] == 1), None)


def _settled(jobs: list[dict[str, Any]], when: float) -> bool:
    """Whether a settled read at `when` counts the run: its newest attempt by then had finished the full tier, not aborted."""
    seen = [j for j in jobs if (_ts(j.get("created_at")) or 0) <= when]
    step = (lg._step(seen[-1], FULL_TIER_STEP) if seen else None) or {}
    ended = _ts(step.get("completed_at"))
    if ended is None or ended > when or step.get("conclusion") in (None, "skipped", *_ABORTED):
        return False
    closed = _ts(seen[-1].get("completed_at"))
    return not (seen[-1].get("conclusion") in _ABORTED and closed is not None and closed <= when)


def _kind(job: Optional[dict[str, Any]]) -> str:
    """batched_out, plans_only, aborted, started or none for one attempt's main-validate job."""
    if job is None:
        return "none"
    step = lg._step(job, FULL_TIER_STEP)
    if job.get("conclusion") == "cancelled" and not job.get("runner_id"):
        return "batched_out"
    if step is None:
        # Seven days after GitHub kills a job at its limit, it lists no steps for it.
        return "aborted" if job.get("conclusion") in _ABORTED and not job.get("steps") else "none"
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
    """ci.yml's push runs on main, oldest first, read a day at a time (GitHub lists at most 1000 runs a query)."""
    start, end = _ts(since) or 0.0, _ts(until) or 0.0
    found: dict[int, dict[str, Any]] = {}
    while start < end:
        stop = min(start + 86400, end)
        span = "..".join(datetime.fromtimestamp(x, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") for x in (start, stop))
        query = urllib.parse.urlencode({"event": "push", "branch": "main", "created": span})
        found.update({r["id"]: r for r in _pages(api, f"actions/workflows/ci.yml/runs?{query}", "workflow_runs")})
        start = stop
    return sorted(found.values(), key=lambda r: (str(r.get("created_at", "")), r["id"]))


def cmd_observe(args: argparse.Namespace, api: Any = None, git: Optional[Git] = None) -> int:
    api = api or GithubApi()
    until = args.until or datetime.now(timezone.utc).isoformat()
    try:
        runs = _window_runs(api, args.since, until)
        return _observe_first(api, runs) if args.first else _observe_window(api, git or Git(), runs, args)
    except GateError as exc:
        print(f"observe=error {exc}")
        return 1


def _chain(runs: list[dict[str, Any]], jobs: dict[int, list[dict[str, Any]]], started: list[dict[str, Any]]) -> bool:
    """Every started run recorded the prev a settled read saw while its range step ran: the nearest earlier run whose newest
    attempt by then had finished its full tier. A link that attempt-1 order alone would not give is printed."""
    at = {str(r.get("head_sha")): i for i, r in enumerate(runs)}
    ok, before = True, None
    for run in started:
        prev = run["note"].get("prev")
        reads = [t for t in (_ts(run["read"].get(k)) for k in ("started_at", "completed_at")) if t is not None]
        earlier = runs[: at[run["head"]]][::-1]
        seen = {next((str(r["head_sha"]) for r in earlier if _settled(jobs[r["id"]], t)), None) for t in reads}
        if not (prev in seen if prev in at else prev and None in seen):
            ok = False
            print(f"chain_break run={run['run']} recorded_prev={prev} expected={sorted(map(str, seen))}")
        elif before and prev != before:
            print(f"chain_moved run={run['run']} recorded_prev={prev} attempt1_prev={before}")
        before = run["head"]
    return ok


def _accounted(git: Git, tiers: list[dict[str, Any]]) -> int:
    """Count main's own first-parent commits, from the first recorded prev to the last finished head, by the finished run
    that holds each; returns how many no finished run holds."""
    order = git.out("rev-list", "--first-parent", "--reverse", "origin/main").split()
    pos = {sha: i for i, sha in enumerate(order)}
    held: dict[int, str] = {}
    low, high = len(order), -1
    for tier in sorted((t for t in tiers if t["step"].get("completed_at")), key=lambda t: str(t["step"]["completed_at"])):
        head, prev = pos.get(tier["head"]), pos.get(str(tier["note"].get("prev")))
        if head is None:
            raise GateError(f"{tier['head']} is not on origin/main here; git fetch origin main")
        low, high = min(low, head if prev is None else prev + 1), max(high, head)
        for i in range(head + 1 if prev is None else prev + 1, head + 1):
            held.setdefault(i, str(tier["step"]["conclusion"]))
    items = range(low, high + 1)
    passed, lost = sum(held.get(i) == "success" for i in items), [i for i in items if i not in held]
    print(f"items={len(items)} passed={passed} red={len(items) - passed - len(lost)} unaccounted={len(lost)}")
    for i in lost:
        print(f"unaccounted_merge commit={order[i]}")
    return len(lost)


def _observe_window(api: Any, git: Git, runs: list[dict[str, Any]], args: argparse.Namespace) -> int:
    counts = {"started": 0, "plans_only": 0, "aborted": 0, "batched_out": 0, "none": 0}
    spans: list[tuple[float, float]] = []
    tiers: list[dict[str, Any]] = []
    with ThreadPoolExecutor(READERS) as pool:
        jobs = dict(zip([r["id"] for r in runs], pool.map(lambda r: _main_jobs(api, r), runs)))
    runner_min = 0.0
    for run in runs:
        job = _first_attempt(jobs[run["id"]])
        counts[_kind(job)] += 1
        if _kind(job) == "aborted":
            print(f"aborted_run run={run['id']} head={run.get('head_sha')}")
        if job and job.get("runner_id") and job.get("started_at"):
            end = _ts(job.get("completed_at")) or time.time()
            spans.append((_ts(job["started_at"]) or end, end))
            runner_min += _minutes(job.get("started_at"), job.get("completed_at"))
        for each in jobs[run["id"]]:
            if _kind(each) == "started":
                tiers.append(
                    {
                        "run": run["id"],
                        "head": str(run.get("head_sha")),
                        "attempt": each["run_attempt"],
                        "note": each["note"],
                        "read": lg._step(each, RANGE_STEP) or {},
                        "step": lg._step(each, FULL_TIER_STEP) or {},
                    }
                )
    started = [t for t in tiers if t["attempt"] == 1]
    overlap, merges = _max_overlap(spans), len(runs)
    chain_ok = args.baseline or _chain(runs, jobs, started)
    print(f"window since={args.since} runs={merges} baseline={args.baseline}")
    print(f"started={counts['started']} plans_only_runs={counts['plans_only']} aborted_runs={counts['aborted']}")
    print(f"batched_out={counts['batched_out']} max_overlap={overlap} prev_chain_ok={chain_ok} merges={merges}")
    sizes = [int(s["note"].get("commits", 1)) for s in started]
    print(f"median_batch={statistics.median(sizes) if sizes else 0} largest_batch={max(sizes, default=0)}")
    print(f"runner_minutes_per_merge={runner_min / merges if merges else 0:.2f}")
    minutes = [_minutes(s["step"].get("started_at"), s["step"].get("completed_at")) for s in started]
    for s, size in zip(started, sizes):
        if size > 1:
            print(f"multi_merge_run run={s['run']} commits={size} full_tier={s['step'].get('conclusion')}")
            if s["step"].get("conclusion") != "success":
                print(f"multi_merge_non_success run={s['run']} full_tier={s['step'].get('conclusion')}")
    for size in sorted(set(sizes)):
        mins = sorted(m for m, n in zip(minutes, sizes) if n == size)
        print(f"full_tier_minutes commits={size} n={len(mins)} p50={statistics.median(mins):.1f} max={mins[-1]:.1f}")
    if args.baseline:
        if counts["started"] < 50:
            print(f"SHORTFALL started={counts['started']} is under the 50 the baseline needs")
        return 0
    return 0 if _accounted(git, tiers) == 0 and overlap <= 1 and chain_ok else 1


def _observe_first(api: Any, runs: list[dict[str, Any]]) -> int:
    for run in runs:
        job = _first_attempt(_main_jobs(api, run))
        if _kind(job) not in ("started", "aborted") or job is None:
            continue
        step = lg._step(job, RANGE_STEP) or {}
        arts = api.get(f"actions/runs/{run['id']}/artifacts?per_page=100").get("artifacts", [])
        listed = any(a.get("name") == RECORD_ARTIFACT for a in arts)
        jobs = api.get(f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100").get("jobs", [])
        closure = next((j for j in jobs if j.get("name") == CLOSURE_JOB), None)
        alarm = (lg._step(closure, ALARM_STEP) if closure else None) or {}
        done = alarm.get("status") == "completed"
        print(
            f"first_run={run['id']} range_step={step.get('conclusion')} notice={job['note']} "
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
