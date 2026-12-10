"""Hourly sweep that has the telemetry writer ingest every staged persona transcript (rec-6170, Decision 304).

One pass: fence guard, writer readiness, delivery from the S3 staging listing (one verb call per key), accounting from
GitHub. Every S3 call goes through rec-6084's StagedStore; this module imports no boto3 (Decision 293). Prints fixed tokens,
counts, run ids, attempts, job and route names and stamps only: never a URL, host, bucket, key, body or exception message
(Decision 290 cl.2).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts.personas import resolve_pr
from scripts.personas import telemetry_send as ts
from scripts.personas import transcript_ingest_cursor as cur
from scripts.personas.telemetry_send_cursor import _stamp
from scripts.personas.transcript_ingest_account import account
from scripts.telemetry_capture.ci_pass import project_ref_home
from scripts.telemetry_capture.transport import COMPONENT, RETRY_STATUSES, Budget, CaptureUnavailable, make_client
from src.common.ducklake_runtime import TELEMETRY_PROD_DATA_PATH
from src.common.ducklake_telemetry_blobstore import BlobStoreAccessError, BlobStoreUnavailableError
from src.common.ducklake_telemetry_staged_store import EXPLICIT_DENY, make_staging_store
from src.telemetry import staging

ACTION = "ingest_staged_transcripts"
BUDGET_S = 300.0
STOP_TAKING_S = 130.0
AGING = timedelta(days=5)
FENCE_KEY = ("0", 1, "run", "fence-probe")
PREFIX = f"{staging.STAGING_ROOT}/{staging.PERSONA_VERDICT_SURFACE}/{staging.LAYOUT_VERSION}/"
RECORDED: dict[tuple[int, str | None], str] = {
    (413, "staged_too_large"): "staged_too_large",
    (422, "staged_invalid"): "staged_invalid",
}
WRITER: dict[tuple[int, str | None], str] = {
    (403, "staging_disabled"): "staging_disabled",
    (403, "tenant_unresolved"): "tenant_unresolved",
    (400, "bad_request"): "bad_request",
    (409, "grain_conflict"): "grain_conflict",
    (422, "blob_not_verified"): "blob_not_verified",
    (500, "blob_store_access"): "blob_store_access",
}
PROBE_TOKENS = frozenset({EXPLICIT_DENY, "readable", "no_such_key", "access_denied_other", "error"})
FENCE_FAIL = frozenset({"readable", "access_denied_other"})
CAPTURE_ERA_TOKENS = (
    "accounted",
    "red",
    "no_upload",
    "upload_failed",
    "no_artifact",
    "expired_unseen",
    "baselined_capture_era",
)
HELD_STATUSES = RETRY_STATUSES | {502, 504}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def judge(status: int, body: Any) -> tuple[str, str]:
    """(cursor state, end token) for one verb answer; the token comes from a closed set, never the writer's text."""
    etype = body.get("error_type") if isinstance(body, dict) else None
    pair = (status, etype)
    if status == 200:
        return (
            (cur.DONE, cur.INGESTED) if isinstance(body, dict) and body.get("complete") is True else (cur.HELD, "incomplete")
        )
    if status in HELD_STATUSES or pair in {(409, "project_unregistered"), (404, "staged_unreadable")}:
        return cur.HELD, "held"
    if pair in RECORDED:
        return cur.DONE, RECORDED[pair]
    return cur.REFUSED, WRITER.get(pair, "writer_other")


class Pass:
    def __init__(self, repo: str, token: str, cursor: dict[str, Any], present: bool, now: datetime) -> None:
        self.repo, self.token, self.cursor, self.present, self.now = repo, token, cursor, present, now
        self.budget = Budget.start(BUDGET_S)
        self.counts: Counter[str] = Counter()
        self.lines: list[str] = []
        self.fence = "error"
        self.probe = "none"
        self.canary = "none"
        self.fence_red = False
        self.writer = "unready"
        self.s3_listing = "incomplete"
        self.store: Any = None
        self.client: Any = None
        self.project_ref: str | None = None
        self.verb_ms: list[int] = []

    def end(self, rid: str, attempt: int, job: str, route: str, token: str) -> None:
        self.lines.append(f"end run={rid} attempt={attempt} job={job} route={route} outcome={token}")
        self.counts[f"end_{token}"] += 1

    def open_store(self) -> None:
        try:
            self.store = make_staging_store(TELEMETRY_PROD_DATA_PATH, os.environ.get("AWS_REGION", ""))
        except Exception:  # noqa: BLE001 -- fixed token, never the message
            return
        try:
            canary = self.store.probe_staged(staging.staging_key(*FENCE_KEY))
        except Exception:  # noqa: BLE001 -- fixed token, never the message
            canary = "error"
        self.canary = canary if canary in PROBE_TOKENS else "other"

    def guard(self, listed: list[tuple[str, Any]]) -> None:
        """Fence-effect guard on the newest listed staged key (parseable or not), before any verb call."""
        if not listed:
            self.fence = "unprobed"
            return
        newest = max(listed, key=lambda item: (item[1], item[0]))[0]
        try:
            probe = self.store.probe_staged(newest)
        except Exception:  # noqa: BLE001 -- fixed token, never the message
            self.fence = "error"
            return
        self.probe = probe if probe in PROBE_TOKENS else "other"
        self.fence = "pass" if probe == EXPLICIT_DENY else "fail" if probe in FENCE_FAIL else "error"

    def ready(self) -> None:
        self.project_ref = project_ref_home(Path.cwd())
        if self.project_ref is None:
            return
        try:
            self.client = make_client(os.environ, None, Budget.start(BUDGET_S - STOP_TAKING_S))
            status, body = self.client.invoke({"action": "describe"})
        except (CaptureUnavailable, OSError, TimeoutError):
            return
        if status == 200 and isinstance(body, dict) and ACTION in (body.get("actions") or []):
            self.writer = "ready"

    def parse(self, key: str) -> tuple[str, int, str, str] | None:
        parts = key[len(PREFIX) :].split("/") if key.startswith(PREFIX) else []
        try:
            rid, attempt, job, name = parts[0], int(parts[1]), parts[2], parts[3]
            if len(parts) != 4 or not name.endswith(".json"):
                return None
            route = name[: -len(".json")]
            return (rid, attempt, job, route) if staging.staging_key(rid, attempt, job, route) == key else None
        except (IndexError, ValueError):
            return None

    def deliver(self) -> None:
        if self.store is None:
            return
        try:
            listed = self.store.list_staged(PREFIX)
        except (BlobStoreUnavailableError, BlobStoreAccessError, ValueError):
            return
        self.s3_listing = "complete"
        self.guard(listed)
        keys: dict[str, Any] = self.cursor["keys"]
        offers: list[tuple[int, datetime, str, tuple[str, int, str, str]]] = []
        names: set[str] = set()
        for key, modified in listed:
            parsed = self.parse(key)
            if parsed is None:
                self.counts["unparseable"] += 1
                self.lines.append("unparseable_key")
                continue
            name = cur.key_name(*parsed)
            names.add(name)
            entry = keys.get(name)
            if isinstance(entry, dict) and entry.get("state") == cur.DONE:
                continue
            first = 0 if entry is None else 1
            offers.append((first, modified, name, parsed))
            if entry is None:
                keys[name] = {
                    "state": cur.DEFERRED,
                    "outcome": "deferred",
                    "last_modified": _stamp(modified),
                    "first_seen": _stamp(self.now),
                    "recorded_at": _stamp(self.now),
                }
        self.counts["keys"] = len(names)
        for _, modified, name, parsed in sorted(offers, key=lambda o: (o[0], o[1])):
            attempted = self.writer == "ready" and self.budget.remaining() >= STOP_TAKING_S
            if attempted:
                self.offer(name, parsed)
            self.after(name, parsed, modified, attempted)
        for name in [n for n, e in keys.items() if n not in names and isinstance(e, dict) and e.get("state") != cur.DONE]:
            rid, attempt, job, route = name.split("/", 3)
            self.counts["expired"] += 1
            self.end(rid, int(attempt), job, route, "expired")
            del keys[name]
        cur.prune_keys(self.cursor, names, self.now)

    def offer(self, name: str, parsed: tuple[str, int, str, str]) -> None:
        rid, attempt, job, route = parsed
        began = time.monotonic()
        try:
            status, body = self.client.invoke_once(
                {
                    "action": ACTION,
                    "project_ref": self.project_ref,
                    "component": COMPONENT,
                    "run_id": rid,
                    "run_attempt": attempt,
                    "job": job,
                    "route": route,
                }
            )
        except (OSError, TimeoutError):
            status, body = 0, None
        self.verb_ms.append(int((time.monotonic() - began) * 1000))
        state, token = judge(status, body)
        entry = self.cursor["keys"][name]
        if state == cur.DONE:
            entry.update(state=cur.DONE, outcome=token, recorded_at=_stamp(self.now))
            self.counts["ingested" if token == cur.INGESTED else "recorded_red"] += 1
        elif state == cur.HELD and entry.get("state") == cur.REFUSED:
            self.counts["refused"] += 1
            token = str(entry["outcome"])
        elif state == cur.HELD:
            streak = entry.get("state") == cur.HELD
            entry.update(state=cur.HELD, outcome="held_streak" if streak else token)
            self.counts["held_streak" if streak else "held"] += 1
        else:
            entry.update(state=cur.REFUSED, outcome=token)
            self.counts["refused"] += 1
        self.end(rid, attempt, job, route, str(entry["outcome"]))

    def after(self, name: str, parsed: tuple[str, int, str, str], modified: datetime, attempted: bool) -> None:
        entry = self.cursor["keys"][name]
        if not attempted and entry.get("state") == cur.REFUSED:
            self.counts["refused"] += 1
            self.end(parsed[0], parsed[1], parsed[2], parsed[3], str(entry["outcome"]))
        elif not attempted:
            self.counts["deferred"] += 1
        if entry.get("state") != cur.DONE and self.now - modified > AGING:
            self.counts["aging"] += 1
            self.end(parsed[0], parsed[1], parsed[2], parsed[3], "aging")

    def rate_remaining(self) -> int:
        try:
            status, raw = resolve_pr.request("GET", "/rate_limit", self.token)
            return int(json.loads(raw)["resources"]["core"]["remaining"]) if status == 200 else -1
        except (OSError, TimeoutError, ValueError, KeyError, TypeError):
            return -1


def run_pass(args: argparse.Namespace) -> int:
    now = _utcnow()
    token = os.environ.get("GH_TOKEN", "")
    if not token:
        print("PERSONA_TRANSCRIPT_INGEST error=no_token")
        return 1
    cursor_path = Path(args.cursor)
    cursor, present = cur.load(cursor_path, now)
    p = Pass(args.repo, token, cursor, present, now)
    acct: Counter[str] = Counter()
    lines: list[str] = []
    sweep = ts.Sweep(args.repo, token, Path.cwd(), {"runs": {}, "unreadable": {}}, now, False, p.budget)
    try:
        for step in (p.open_store, p.ready, p.deliver):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 -- one fixed class token, never a message
                p.counts["exception"] += 1
                print(f"PERSONA_TRANSCRIPT_INGEST error={type(exc).__name__}")
        try:
            listed = None if p.s3_listing != "complete" else set(cursor["keys"])
            acct, lines = account(sweep, cursor, listed, now, present)
        except Exception as exc:  # noqa: BLE001 -- one fixed class token, never a message
            p.counts["exception"] += 1
            print(f"PERSONA_TRANSCRIPT_INGEST error={type(exc).__name__}")
    finally:
        try:
            cur.save(cursor_path, cursor, now)
        except OSError:
            p.counts["exception"] += 1
    p.fence_red = p.fence == "unprobed" and any(acct[t] for t in CAPTURE_ERA_TOKENS)
    for line in [*p.lines, *lines]:
        print(line)
    print(f"fence={p.fence}")
    print(summary(p, acct, present))
    c = p.counts
    runs_red = acct["red"] + acct["unreadable"] + acct["account_late"] + acct["repo_unreadable"] + acct["listing_incomplete"]
    runs_red += acct["baselined_capture_era"] + acct["expired_unseen"]
    red = c["refused"] + c["held_streak"] + c["aging"] + c["expired"] + c["unparseable"] + c["recorded_red"] + c["exception"]
    fence_bad = p.fence_red or p.fence not in ("pass", "unprobed")
    return 1 if red or runs_red or fence_bad or p.writer != "ready" or p.s3_listing != "complete" else 0


def summary(p: Pass, acct: Counter[str], present: bool) -> str:
    c = p.counts
    listing = "incomplete" if acct["listing_incomplete"] else "complete"
    parts = [
        f"keys={c['keys']}",
        f"ingested={c['ingested']}",
        f"held={c['held']}",
        f"held_streak={c['held_streak']}",
        f"refused={c['refused']}",
        f"recorded_red={c['recorded_red']}",
        f"deferred={c['deferred']}",
        f"aging={c['aging']}",
        f"expired={c['expired']}",
        f"unparseable={c['unparseable']}",
        f"verb_calls={len(p.verb_ms)}",
        f"verb_ms_max={max(p.verb_ms, default=0)}",
        f"runs_accounted={acct['accounted']}",
        f"runs_red={acct['red']}",
        f"unreadable={acct['unreadable']}",
        f"deferred_run={acct['deferred_run']}",
        f"account_late={acct['account_late']}",
        f"held_run={acct['held']}",
        f"baselined_pre_capture={acct['baselined_pre_capture']}",
        f"baselined_capture_era={acct['baselined_capture_era']}",
        f"pre_capture={acct['pre_capture']}",
        f"foreign={acct['foreign']}",
        f"gets={acct['gets']}",
        f"rate_remaining={p.rate_remaining()}",
        f"fence={p.fence}",
        f"fence_probe={p.probe}",
        f"fence_canary={p.canary}",
        f"unprobed_capture_era={int(p.fence_red)}",
        f"writer={p.writer}",
        f"s3_listing={p.s3_listing}",
        f"listing={listing}",
        f"cursor={'present' if present else 'missing'}",
    ]
    return "PERSONA_TRANSCRIPT_INGEST " + " ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="transcript_ingest")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--cursor", required=True)
    args = parser.parse_args(argv)
    try:
        return run_pass(args)
    except Exception as exc:  # noqa: BLE001 -- a fixed class token, never a traceback or message
        print(f"PERSONA_TRANSCRIPT_INGEST error={type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
