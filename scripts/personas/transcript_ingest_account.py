"""Accounting half of the persona transcript ingest sweep (rec-6170): every main persona-verdict run gets one account line
and each route one end line, from the results artifact's transcript status files. Reads GitHub through telemetry_send's
Sweep (get, admit, download, lost); prints fixed tokens, run ids, job and route names only (Decision 290 cl.2).
"""

from __future__ import annotations

import io
import json
import urllib.parse
import zipfile
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from scripts.personas import resolve_pr
from scripts.personas import telemetry_send as ts
from scripts.personas.telemetry_send_cursor import _parse, _stamp
from scripts.personas.transcript_ingest_cursor import DELIVERED, DONE, INGESTED, NOTHING_OWED, PENDING, key_name
from src.telemetry import staging

CAPTURE_MARKER = "scripts/personas/transcript_stage.py"
LISTING_HOURS = 42
GET_CAP = 200
STOP_S = 60.0
LATE = timedelta(hours=24)
BASELINE_WINDOW = timedelta(hours=3)
NON_ROUTE = ("telemetry-", "transcript-", "outage-")
STATUS_FILE = "transcript-"
LOST_TOKENS = ("no_upload", "upload_failed", "no_artifact", "expired_unseen")


class _Hold(Exception):
    """A transient read fault: the run stays unrecorded with a one-pass streak."""


class Accounting:
    def __init__(self, sweep: ts.Sweep, cursor: dict[str, Any], listed: set[str] | None, started: datetime) -> None:
        self.sw, self.cur, self.listed, self.started = sweep, cursor, listed, started
        self.counts: Counter[str] = Counter()
        self.lines: list[str] = []
        self.stopped = False
        self.missing_cursor = False
        self.baseline_at: datetime | None = None

    def end(self, rid: str, attempt: int, job: str, route: str, token: str) -> None:
        self.lines.append(f"end run={rid} attempt={attempt} job={job} route={route} outcome={token}")

    def account(self, rid: str, attempt: Any, token: str, staged: int = 0) -> None:
        self.counts[token] += 1
        self.lines.append(f"account run={rid} attempt={attempt} outcome={token} staged={staged}")

    def record(self, rid: str, attempt: int) -> None:
        self.cur["runs"][rid] = {"attempt": attempt, "recorded_at": _stamp(self.sw.now)}
        self.cur["unreadable"].pop(rid, None)

    def recorded(self, rid: str, attempt: int) -> bool:
        entry = self.cur["runs"].get(rid)
        return isinstance(entry, dict) and isinstance(entry.get("attempt"), int) and attempt <= entry["attempt"]

    def list_runs(self) -> tuple[list[dict[str, Any]], bool]:
        since = _stamp(self.sw.now - timedelta(hours=LISTING_HOURS))
        runs: list[dict[str, Any]] = []
        for page in range(1, ts.PAGE_CAP + 1):
            query = urllib.parse.urlencode({"created": f">={since}", "per_page": ts.PAGE_SIZE, "page": page}, safe=">=")
            try:
                batch = self.sw.get(
                    f"/repos/{self.sw.repo}/actions/workflows/{ts.WORKFLOW}/runs?{query}", stage="listing", counted=False
                )["workflow_runs"]
            except (ts._Unreadable, KeyError, TypeError):
                return runs, False
            runs += [r for r in batch if isinstance(r, dict)]
            if len(batch) < ts.PAGE_SIZE:
                return runs, True
        return runs, False

    def rate_exhausted(self) -> bool:
        try:
            status, raw = resolve_pr.request("GET", "/rate_limit", self.sw.token)
            return status == 200 and json.loads(raw)["resources"]["core"]["remaining"] == 0
        except (OSError, TimeoutError, ValueError, KeyError, TypeError):
            return False

    def era(self, sha: str) -> str:
        """capture or pre_capture for a head_sha, one cached contents read; any other answer is a transient hold."""
        shas = self.cur["shas"]
        if isinstance(shas.get(sha), dict):
            return str(shas[sha]["era"])
        self.sw.gets += 1
        try:
            status, _ = resolve_pr.request("GET", f"/repos/{self.sw.repo}/contents/{CAPTURE_MARKER}?ref={sha}", self.sw.token)
        except (OSError, TimeoutError):
            raise _Hold from None
        if status not in (200, 404):
            raise _Hold
        era = "capture" if status == 200 else "pre_capture"
        shas[sha] = {"era": era, "recorded_at": _stamp(self.sw.now)}
        return era

    def hold(self, rid: str, attempt: int, cls: str) -> None:
        """First transient pass: counted, streak opened. The same run still unreadable next pass reds."""
        streaks = self.cur["unreadable"]
        if isinstance(streaks.get(rid), dict):
            self.record(rid, attempt)
            self.account(rid, attempt, "unreadable")
            return
        streaks[rid] = {"attempt": attempt, "class": cls, "recorded_at": _stamp(self.sw.now)}
        self.account(rid, attempt, "held")

    def run(self, run: dict[str, Any]) -> None:
        try:
            rid, attempt = str(int(run["id"])), int(run["run_attempt"])
            created = _parse(run.get("created_at"))
        except (KeyError, TypeError, ValueError):
            self.account("unknown", "unknown", "unreadable")
            return
        if created is None:
            self.account(rid, attempt, "unreadable")
            self.record(rid, attempt)
            return
        if self.recorded(rid, attempt):
            return
        if run.get("status") != "completed":
            if self.sw.now - created > LATE:
                self.record(rid, attempt)
                self.account(rid, attempt, "account_late")
            return
        if self.stopped or self.sw.gets >= GET_CAP or self.sw.budget.remaining() < STOP_S:
            self.defer(rid, attempt, created)
            return
        try:
            self.read(rid, attempt, run, created)
        except ts._Unreadable as exc:
            self.fault(rid, attempt, exc.cls)
        except _Hold:
            self.hold(rid, attempt, "network")

    def fault(self, rid: str, attempt: int, cls: str) -> None:
        if cls in ts.TRANSIENT_CLASSES:
            self.hold(rid, attempt, cls)
        elif cls == "http_4xx" and self.rate_exhausted():
            self.stopped = True
            self.hold(rid, attempt, cls)
        else:
            self.record(rid, attempt)
            self.account(rid, attempt, "unreadable")

    def defer(self, rid: str, attempt: int, created: datetime) -> None:
        if self.sw.now - created > LATE:
            self.record(rid, attempt)
            self.account(rid, attempt, "account_late")
        else:
            self.counts["deferred_run"] += 1
            self.lines.append(f"account run={rid} attempt={attempt} outcome=deferred_run staged=0")

    def read(self, rid: str, attempt: int, run: dict[str, Any], created: datetime) -> None:
        if self.sw.admit(run) == "foreign":
            self.record(rid, attempt)
            self.account(rid, attempt, "foreign")
            return
        sha = str(run.get("head_sha") or "")
        if self.missing_cursor and self.baseline_at is not None and created < self.baseline_at:
            self.baselined(rid, attempt, sha)
            return
        listing = self.sw.get(f"/repos/{self.sw.repo}/actions/runs/{rid}/artifacts?per_page=100", stage="artifacts")
        kept = [
            a
            for a in listing.get("artifacts", [])
            if isinstance(a, dict) and a.get("name") in ts.ARTIFACTS and a.get("expired") is not True
        ]
        if not kept:
            expired = any(
                isinstance(a, dict) and a.get("name") in ts.ARTIFACTS and a.get("expired") is True
                for a in listing.get("artifacts", [])
            )
            self.lost(rid, attempt, run, expired)
            return
        routes: list[tuple[str, str, str, int | None]] = []
        for artifact in kept:
            for member in self.members(artifact, rid, attempt):
                if member[:2] + member[3:] not in {m[:2] + m[3:] for m in routes}:
                    routes.append(member)
        self.classify(rid, attempt, sha, run, routes)

    def baselined(self, rid: str, attempt: int, sha: str) -> None:
        self.record(rid, attempt)
        self.account(rid, attempt, "baselined_capture_era" if self.era(sha) == "capture" else "baselined_pre_capture")

    def lost(self, rid: str, attempt: int, run: dict[str, Any], expired: bool) -> None:
        before = Counter(self.sw.counts)
        self.sw.lost(rid, attempt, run, False, expired)
        delta = self.sw.counts - before
        token = next((t for t in LOST_TOKENS if delta[t]), "no_upload")
        self.record(rid, attempt)
        self.account(rid, attempt, token)

    @staticmethod
    def producing_attempt(archive: zipfile.ZipFile, route: str, run_attempt: int) -> int | None:
        """The one execution_attempt every telemetry_sessions row of the route's telemetry member carries, else None."""
        try:
            doc = json.loads(archive.read(f"telemetry-{route}.json"))
            attempts = {
                row["execution_attempt"]
                for batch in doc["batches"]
                if isinstance(batch, dict) and batch.get("table") == "telemetry_sessions"
                for row in batch["rows"]
            }
        except (KeyError, ValueError, TypeError, RuntimeError, NotImplementedError, EOFError, zipfile.BadZipFile):
            return None
        if len(attempts) != 1:
            return None
        value = next(iter(attempts))
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= run_attempt:
            return None
        return value

    def members(self, artifact: dict[str, Any], rid: str, run_attempt: int) -> list[tuple[str, str, str, int | None]]:
        job = ts.ARTIFACTS[artifact["name"]][0]
        size = artifact.get("size_in_bytes")
        if not isinstance(size, int) or size > ts.BODY_CAP:
            raise ts._Unreadable("artifact", "body")
        data = self.sw.download(artifact.get("id"), rid)
        if data is None:
            raise ts._Unreadable("download", "network")
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
            names = [n for n in archive.namelist() if "/" not in n]
            routes = {n[:-5] for n in names if n.endswith(".json") and not n.startswith(NON_ROUTE)}
            statuses: dict[str, str] = {}
            for n in names:
                if n.startswith(STATUS_FILE) and n.endswith(".status"):
                    route = n[len(STATUS_FILE) : -len(".status")]
                    statuses[route] = archive.read(n).decode("utf-8", errors="replace")
                    routes.add(route)
            return [
                (job, route, statuses.get(route, ""), self.producing_attempt(archive, route, run_attempt))
                for route in sorted(routes)
            ]
        except (zipfile.BadZipFile, ValueError, RuntimeError, NotImplementedError, EOFError):
            raise ts._Unreadable("zip", "body") from None

    def route_token(self, rid: str, produced: int | None, job: str, route: str, text: str, sha: str) -> str:
        if not text:
            return "status_missing" if self.era(sha) == "capture" else "pre_capture"
        status = staging.parse_status(text)
        if status.kind == staging.STAGED:
            if produced is None:
                return "attempt_unknown"
            entry = self.cur["keys"].get(key_name(rid, produced, job, route))
            if isinstance(entry, dict):
                return INGESTED if entry.get("state") == DONE and entry.get("outcome") == INGESTED else str(entry["outcome"])
            return "staged_missing" if self.listed is not None else "deferred_run"
        if status.kind == "skipped" and status.cls == "no_events":
            return NOTHING_OWED
        if status.kind == "skipped":
            return f"skipped_{status.cls}"
        if status.kind == "failed":
            return f"failed_{status.cls}"
        return "status_unreadable"

    def classify(
        self, rid: str, attempt: int, sha: str, run: dict[str, Any], routes: list[tuple[str, str, str, int | None]]
    ) -> None:
        tokens = [
            (job, route, self.route_token(rid, produced, job, route, text, sha), produced or attempt)
            for job, route, text, produced in routes
        ]
        updated = _parse(run.get("updated_at")) or self.sw.now
        if self.listed is not None:
            tokens = [
                (j, r, "deferred_run" if t == "staged_missing" and updated >= self.started else t, a) for j, r, t, a in tokens
            ]
        staged = sum(1 for (_, _, text, _) in routes if text.strip() == staging.STAGED)
        if any(t == "deferred_run" for _, _, t, _ in tokens):
            self.defer(rid, attempt, _parse(run.get("created_at")) or self.sw.now)
            return
        for job, route, token, produced in tokens:
            self.end(rid, produced, job, route, token)
        if tokens and all(t == "pre_capture" for _, _, t, _ in tokens):
            outcome = "pre_capture"
        elif all(t in DELIVERED or t in PENDING or t == "pre_capture" for _, _, t, _ in tokens):
            outcome = "accounted"
        else:
            outcome = "red"
        self.record(rid, attempt)
        self.account(rid, attempt, outcome, staged)


def account(
    sweep: ts.Sweep, cursor: dict[str, Any], listed: set[str] | None, started: datetime, present: bool
) -> tuple[Counter[str], list[str]]:
    """One accounting pass; returns (counters, lines). Counter names are the run-level tokens plus the fault flags."""
    acct = Accounting(sweep, cursor, listed, started)
    acct.missing_cursor = not present
    if not present:
        acct.baseline_at = sweep.now - BASELINE_WINDOW
    try:
        sweep.repo_id = int(sweep.get(f"/repos/{sweep.repo}", stage="repo", counted=False)["id"])
    except (ts._Unreadable, KeyError, TypeError, ValueError):
        acct.counts["repo_unreadable"] += 1
        acct.lines.append("account repo=unreadable")
        return acct.counts, acct.lines
    runs, complete = acct.list_runs()
    if not complete:
        acct.counts["listing_incomplete"] += 1
    for run in sorted(runs, key=lambda r: (str(r.get("created_at")), str(r.get("id")))):
        acct.run(run)
    if complete:
        listed_ids = {str(r.get("id")) for r in runs}
        for rid, entry in list(cursor["unreadable"].items()):
            if rid not in listed_ids and isinstance(entry, dict):
                acct.account(rid, entry.get("attempt", "unknown"), "unreadable")
                cursor["unreadable"].pop(rid, None)
    acct.counts["gets"] = sweep.gets
    return acct.counts, acct.lines


__all__ = ["CAPTURE_MARKER", "GET_CAP", "account"]
