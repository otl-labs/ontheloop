"""After-merge reconcile of the persona telemetry sweep over one closed window (rec-6033, Decision 298 cl.5).

Classes every main persona-verdict run listed in [T0, T1) by the last end line the sweeps printed for it and by the
warehouse's root sessions. Exit 1 on an open, missing, foreign or unaccounted run or any failed read. Prints only fixed
tokens, counts, run ids and stamps (Decision 290 cl.2).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from scripts.personas import telemetry_send as ts
from scripts.personas.resolve_pr import request
from scripts.personas.telemetry_send_cursor import _parse, _stamp

SEND_WORKFLOW = "persona-telemetry-send.yml"
END = re.compile(r"end run=(\d+) attempt=\d+ outcome=([a-z_]+)")
HOST_REF = re.compile(r"gha:(\d+)/")
PAGE = 100
PAGE_CAP = 10
# GitHub serves at most this many results of a created-filtered listing; the page after them is empty with total_count 0.
RESULT_CAP = PAGE * PAGE_CAP
SLICE = timedelta(hours=6)
RED = frozenset({"unreadable", "invalid", "producer_failed", "unsent", "expired_unseen", "aged_out"})
CLASSES = {
    "no_upload": "delivered_nothing",
    "empty": "delivered_nothing",
    "upload_failed": "loss_rec_6128",
    "no_rows": "loss_rec_6128",
    "no_artifact": "loss_rec_5785",
    "baselined": "loss_rec_6124",
    "deferred": "deferred_at_close",
    "transient": "transient_at_close",
    "foreign": "foreign_listed",
}
REPORTED = (
    "delivered delivered_nothing red loss_rec_6128 loss_rec_5785 loss_rec_6124 deferred_at_close transient_at_close "
    "foreign_listed sent_missing unaccounted"
).split()
FAILING = ("deferred_at_close", "transient_at_close", "foreign_listed", "sent_missing", "unaccounted")


class ReadFailed(Exception):
    pass


def _get(path: str, token: str) -> dict[str, Any]:
    try:
        status, raw = request("GET", path, token)
        data = json.loads(raw) if status == 200 else None
    except (OSError, TimeoutError, ValueError):
        raise ReadFailed from None
    if not isinstance(data, dict):
        raise ReadFailed
    return data


def _collect(path: str, key: str, token: str) -> list[dict[str, Any]]:
    """Every row of a paginated listing; one at RESULT_CAP or short of its total_count is a failed read."""
    rows: list[dict[str, Any]] = []
    sep = "&" if "?" in path else "?"
    total = 0
    for page in range(1, PAGE_CAP + 1):
        data = _get(f"{path}{sep}per_page={PAGE}&page={page}", token)
        batch = data.get(key)
        if not isinstance(batch, list):
            raise ReadFailed
        total = data.get("total_count", 0)
        rows += [r for r in batch if isinstance(r, dict)]
        if len(batch) < PAGE:
            break
    if not isinstance(total, int) or len(rows) < total or len(rows) >= RESULT_CAP:
        raise ReadFailed
    return rows


def window_rows(repo: str, token: str, t0: datetime, t1: datetime) -> list[dict[str, Any]]:
    """Every persona-verdict run created in [t0, t1], listed one SLICE at a time (created_at has one-second grain)."""
    rows: list[dict[str, Any]] = []
    start = t0
    while start < t1:
        end = min(start + SLICE, t1)
        last = end if end == t1 else end - timedelta(seconds=1)
        path = f"/repos/{repo}/actions/workflows/{ts.WORKFLOW}/runs?created={_stamp(start)}..{_stamp(last)}"
        rows += _collect(path, "workflow_runs", token)
        start = end
    return rows


def listed_runs(repo: str, token: str, t0: datetime, t1: datetime) -> set[str]:
    repo_id = _get(f"/repos/{repo}", token).get("id")
    out: set[str] = set()
    for run in window_rows(repo, token, t0, t1):
        created = _parse(run.get("created_at"))
        try:
            ok = (
                run.get("status") == "completed"
                and created is not None
                and t0 <= created < t1
                and run["repository"]["id"] == repo_id == run["head_repository"]["id"]
                and (run["head_branch"], run["path"], run["event"]) == ("main", ts.WORKFLOW_PATH, "workflow_run")
            )
            if ok:
                out.add(str(int(run["id"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def warehouse_runs(reader: Any, t0: datetime, t1: datetime) -> set[str]:
    out: set[str] = set()
    day = t0.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= t1 + timedelta(days=1):
        stamp = day.strftime("%Y-%m-%d")
        try:
            rows = reader.named("telemetry_root_sessions", day_from=stamp, day_to=stamp)
        except Exception:  # noqa: BLE001 -- any reader failure is a failed read, never a pass
            raise ReadFailed from None
        for row in rows:
            match = HOST_REF.match(str(row.get("host_run_ref") or ""))
            if match:
                out.add(match.group(1))
        day += timedelta(days=1)
    return out


def last_tokens(repo: str, token: str, t0: datetime) -> dict[str, str]:
    since = _stamp(t0 - timedelta(hours=1))
    path = f"/repos/{repo}/actions/workflows/{SEND_WORKFLOW}/runs?branch=main&created=>={since}"
    done = [r for r in _collect(path, "workflow_runs", token) if r.get("status") == "completed"]
    sweeps = sorted(done, key=lambda r: str(r.get("created_at")))
    last: dict[str, str] = {}
    for sweep in sweeps:
        jobs = _collect(f"/repos/{repo}/actions/runs/{int(sweep['id'])}/jobs?filter=all", "jobs", token)
        for job in sorted(jobs, key=lambda j: str(j.get("started_at"))):
            for rid, outcome in END.findall(_job_log(repo, token, job["id"])):
                last[rid] = outcome
    return last


def _log_get(url: str, token: str, cap: int) -> tuple[int, str | None, bytes]:
    """One authorised GET that follows nothing: (status, Location, body read to cap + 1 on a 200)."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": "persona-telemetry-send"})  # noqa: S310
    try:
        with urllib.request.build_opener(ts._NoRedirect).open(req, timeout=60) as resp:  # noqa: S310
            return resp.status, None, resp.read(cap + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Location"), b""


def _job_log(repo: str, token: str, job_id: Any) -> str:
    """The job's log from a 302 to its https Location, or from a 200 when a proxy already followed it."""
    try:
        url = f"https://api.github.com/repos/{repo}/actions/jobs/{int(job_id)}/logs"
        status, location, body = _log_get(url, token, ts.BODY_CAP)
        if status == 302 and location and location.startswith("https://"):
            status, body = ts._fetch_body(location, ts.BODY_CAP)
    except (OSError, TimeoutError, ValueError, TypeError):
        raise ReadFailed from None
    if status != 200 or len(body) > ts.BODY_CAP:
        raise ReadFailed
    return body.decode("utf-8", errors="replace")


def classify(listed: set[str], warehouse: set[str], last: dict[str, str]) -> tuple[Counter[str], list[str]]:
    counts: Counter[str] = Counter()
    unaccounted: list[str] = []
    for rid in sorted(listed, key=int):
        token = last.get(rid)
        if token is None:
            cls = "delivered" if rid in warehouse else "unaccounted"
        elif token in RED:
            cls = "red"
        elif token in CLASSES:
            cls = CLASSES[token]
        elif token in ("sent", "would_send"):
            cls = "delivered" if rid in warehouse else "sent_missing"
        else:
            cls = "unaccounted"
        counts[cls] += 1
        if cls == "unaccounted":
            unaccounted.append(rid)
    return counts, unaccounted


def reconcile(repo: str, token: str, t0: datetime, t1: datetime, reader: Any) -> int:
    try:
        listed = listed_runs(repo, token, t0, t1)
        warehouse = warehouse_runs(reader, t0, t1)
        last = last_tokens(repo, token, t0)
    except ReadFailed:
        print("PERSONA_TELEMETRY_RECONCILE error=read_failed")
        return 1
    counts, unaccounted = classify(listed, warehouse, last)
    body = " ".join(f"{name}={counts[name]}" for name in REPORTED)
    print(
        f"PERSONA_TELEMETRY_RECONCILE window={_stamp(t0)}..{_stamp(t1)} listed={len(listed)} warehouse={len(warehouse)} {body}"
    )
    for rid in unaccounted:
        print(f"unaccounted run={rid}")
    return 1 if any(counts[name] for name in FAILING) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="telemetry_send_reconcile")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--from", dest="t0", required=True)
    parser.add_argument("--to", dest="t1", required=True)
    args = parser.parse_args(argv)
    t0, t1, token = _parse(args.t0), _parse(args.t1), os.environ.get("GH_TOKEN", "")
    if t0 is None or t1 is None or not token or t1 <= t0:
        print("PERSONA_TELEMETRY_RECONCILE error=bad_input")
        return 1
    try:
        from scripts.telemetry_capture.read_route import make_routed_reader

        reader = make_routed_reader("agent_platform")
        return reconcile(args.repo, token, t0, t1, reader)
    except Exception as exc:  # noqa: BLE001 -- a fixed class token, never a traceback or message
        print(f"PERSONA_TELEMETRY_RECONCILE error={type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
