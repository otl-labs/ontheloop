"""Keyless sweep that sends verdict persona Actions telemetry rows to the telemetry writer (rec-5551, Decision 250 cl.4).

Lists main's persona-verdict.yml runs, admits each from GitHub's own run record, downloads its results artifact without
forwarding the token, validates the rows document and sends it through the capture transport and runner. A cursor of handled
runs makes a sweep idempotent; it also keeps a streak per run unreadable for a transient class, so a passing listed
transient status or network error reds only when the same run is still unreadable on the next sweep (rec-6033). Every
acted-on run ends with one line "end run=<id> attempt=<n> outcome=<token>". Prints counts and fixed tokens
only: never a URL, host, response body or exception message (Decision 290 cl.2). Exit 1 when a run was unreadable, invalid,
unsent or lost, or the listing was incomplete.
"""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from scripts import change_surface
from scripts.personas.execute import registry_key
from scripts.personas.resolve_pr import request
from scripts.personas.run_listing import _Unreadable, list_window
from scripts.personas.telemetry_send_cursor import (  # noqa: F401 -- PRUNE_AGE is read by tests
    PRUNE_AGE,
    _parse,
    _stamp,
    _young,
    load_cursor,
    save_cursor,
)
from scripts.telemetry_capture.ci_pass import project_ref_home
from scripts.telemetry_capture.runner import _describe, _Sender, _Stop
from scripts.telemetry_capture.state import CaptureState
from scripts.telemetry_capture.transport import Budget, CaptureUnavailable, make_client
from src.turn_capture.litellm_producer import PARSER_VERSION, PREVIOUS_VERSIONS, PRODUCER, PRODUCER_VERSION
from src.turn_capture.observations import OBSERVATION_COLUMNS
from src.turn_capture.sessions import AGENT_COLUMNS, SESSION_COLUMNS

WORKFLOW = "persona-verdict.yml"
WORKFLOW_PATH = ".github/workflows/persona-verdict.yml"
UPLOAD_NAME = "Upload verdict results"
UPLOAD_NAME_FALLBACK = "Upload fallback verdict results"
ARTIFACTS = {
    "persona-verdict-results": ("run", UPLOAD_NAME),
    "persona-verdict-results-fallback": ("run-fallback", UPLOAD_NAME_FALLBACK),
}
RESULTS_NAME = re.compile(r"(persona-verdict-results(?:-fallback)?)(?:-[1-9][0-9]*)?")
LISTING_HOURS = 72
SETTLE = timedelta(hours=6)
GET_CAP = 200
BODY_CAP = 5 * 1024 * 1024
BUDGET_S = 600.0
STOP_TAKING_S = 120.0
RETRY_DELAY_S = 2.0
RETRY_CAP = 5
TRANSIENT_CLASSES = frozenset({"http_5xx", "network"})
BASELINE_AGE = timedelta(hours=24)
RETENTION = timedelta(days=1)
MARGIN = timedelta(hours=1)
TABLES = (
    ("telemetry_observations", frozenset(OBSERVATION_COLUMNS)),
    ("telemetry_agents", frozenset(AGENT_COLUMNS)),
    ("telemetry_sessions", frozenset(SESSION_COLUMNS)),
)
DOC_KEYS = frozenset({"batches", "diagnostics", "parser_version", "producer", "producer_version"})
ROUTE = re.compile(r"telemetry-([A-Za-z0-9_-]+)\.json")
STATUS = re.compile(r"telemetry-[A-Za-z0-9_-]+\.status")
COUNTERS = (
    "handled foreign unreadable transient baselined no_upload upload_failed no_artifact expired_unseen deferred sent rows "
    "empty no_rows invalid producer_failed unsent"
).split()
END_ORDER = (
    "unreadable transient unsent invalid producer_failed expired_unseen upload_failed no_artifact no_rows sent would_send "
    "empty no_upload baselined foreign deferred"
).split()
NOT_OUTCOMES = frozenset({"handled", "rows"})


def results_job(name: Any) -> str | None:
    """The job that uploaded a results artifact, named with or without its attempt (rec-6362), else None."""
    match = RESULTS_NAME.fullmatch(name) if isinstance(name, str) else None
    return ARTIFACTS[match.group(1)][0] if match else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _fetch_redirect(url: str, token: str) -> tuple[int, str | None]:
    """One authorised GET that follows nothing: (status, Location)."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": "persona-telemetry-send"})  # noqa: S310
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=60) as resp:  # noqa: S310
            return resp.status, None
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Location")


def _fetch_body(url: str, cap: int) -> tuple[int, bytes]:
    """A GET with no Authorization header, reading at most cap + 1 bytes."""
    req = urllib.request.Request(url, headers={"User-Agent": "persona-telemetry-send"})  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            return resp.status, resp.read(cap + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, b""


@dataclass
class Sweep:
    repo: str
    token: str
    root: Path
    cursor: dict[str, Any]
    now: datetime
    dry_run: bool
    budget: Budget
    counts: Counter[str] = field(default_factory=Counter)
    gets: int = 0
    valid: int = 0
    lines: list[str] = field(default_factory=list)
    repo_id: int | None = None
    stop_reason: str | None = None
    client: Any = None
    protocol: Any = None
    state: CaptureState | None = None
    project_ref: str | None = None
    sent_diag: Counter[str] = field(default_factory=Counter)
    retries: int = 0
    last_tries: int = 0
    skipped: set[str] = field(default_factory=set)

    def get(self, path: str, *, stage: str, counted: bool = True) -> dict[str, Any]:
        """One GET, retried once for a transient failure (a listed status, network, non-object body); never for a 4xx."""
        transient = change_surface.transient_statuses("github")
        tries = 0
        while True:
            tries += 1
            self.gets += counted
            try:
                status, raw = request("GET", path, self.token)
                cls = "http_5xx" if status in transient else "http_4xx"
                if status == 200:
                    data = json.loads(raw)
                    cls = "" if isinstance(data, dict) else "body"
            except (OSError, TimeoutError, http.client.HTTPException):
                cls = "network"
            except ValueError:
                cls = "body"
            if not cls:
                self.last_tries = tries
                return data
            if cls == "http_4xx" or tries > 1 or self.retries >= RETRY_CAP or self.budget.remaining() < STOP_TAKING_S:
                raise _Unreadable(stage, cls, tries)
            self.retries += 1
            time.sleep(RETRY_DELAY_S)

    def list_runs(self, hours: int = LISTING_HOURS, status: str | None = None) -> tuple[list[dict[str, Any]], bool]:
        def fetch(path: str) -> dict[str, Any]:
            return self.get(path, stage="listing", counted=False)

        return list_window(fetch, f"/repos/{self.repo}/actions/workflows/{WORKFLOW}/runs", self.now, hours, status)

    def record(self, rid: str, attempt: int) -> None:
        self.cursor["runs"][rid] = {"attempt": attempt, "recorded_at": _stamp(self.now)}
        self.cursor.setdefault("unreadable", {}).pop(rid, None)

    def handled(self, rid: str, attempt: int) -> bool:
        entry = self.cursor["runs"].get(rid)
        return isinstance(entry, dict) and isinstance(entry.get("attempt"), int) and attempt <= entry["attempt"]

    def admit(self, run: dict[str, Any]) -> str | None:
        """None when the run is main's own persona-verdict run, else foreign. Raises _Unreadable on a missing field."""
        try:
            fields = (
                run["repository"]["id"],
                run["head_repository"]["id"],
                run["head_branch"],
                run["path"],
                run["event"],
            )
        except (KeyError, TypeError):
            raise _Unreadable("admit") from None
        if None in fields:
            raise _Unreadable("admit")
        ok = fields == (self.repo_id, self.repo_id, "main", WORKFLOW_PATH, "workflow_run")
        return None if ok else "foreign"

    def one(self, run: dict[str, Any], baseline_at: datetime) -> None:
        try:
            rid, attempt = str(int(run["id"])), int(run["run_attempt"])
        except (KeyError, TypeError, ValueError):
            self.bad("unknown", "unknown", _Unreadable("listing_row"))
            return
        created = _parse(run.get("created_at"))
        if created is None:
            self.bad(rid, attempt, _Unreadable("listing_row"))
            return
        if self.handled(rid, attempt):
            self.counts["handled"] += 1
            return
        unfinished, age, old = run.get("status") != "completed", self.now - created, created < baseline_at
        aged = old and age > BASELINE_AGE
        if unfinished and (age <= SETTLE or aged):
            self.skipped.add(rid)
            return
        if aged:
            self.counts["baselined"] += 1
            self.record(rid, attempt)
            return
        if self.gets >= GET_CAP or self.budget.remaining() < STOP_TAKING_S:
            if rid in self.cursor.get("unreadable", {}):
                self.bad(rid, attempt, _Unreadable("deferred", "streak", 0))
            else:
                self.counts["deferred"] += 1
            return
        try:
            if self.admit(run) == "foreign":
                self.counts["foreign"] += 1
                self.record(rid, attempt)
                return
            if unfinished and not self.uploads_finished(rid):
                self.skipped.add(rid)
                return
            outcome = self.artifacts(rid, attempt, run, old)
        except _Unreadable as exc:
            self.bad(rid, attempt, exc)
            return
        if outcome:
            self.record(rid, attempt)

    def act(self, run: dict[str, Any], baseline_at: datetime) -> None:
        """One run, plus its end line: the highest outcome counter the run added."""
        before = Counter(self.counts)
        self.one(run, baseline_at)
        self.end_line(str(run.get("id")), run.get("run_attempt"), self.counts - before)

    def end_line(self, rid: str, attempt: Any, delta: Counter[str]) -> None:
        tokens = [t for t in delta if t not in NOT_OUTCOMES]
        if tokens:
            top = min(tokens, key=lambda t: END_ORDER.index(t) if t in END_ORDER else -1)
            self.lines.append(f"end run={rid} attempt={attempt} outcome={top}")

    def bad(self, rid: str, attempt: Any, exc: _Unreadable) -> None:
        """A transient class reds only when the same run was already unreadable for one on the previous sweep."""
        token = "unreadable"
        if exc.cls in TRANSIENT_CLASSES and rid.isdigit():
            streaks = self.cursor.setdefault("unreadable", {})
            if not isinstance(streaks.get(rid), dict):
                token = "transient"
            streaks[rid] = {"attempt": attempt, "class": exc.cls, "recorded_at": _stamp(self.now)}
        self.counts[token] += 1
        self.lines.append(f"{token} run={rid} attempt={attempt} stage={exc.stage} class={exc.cls} tries={exc.tries}")

    def unlisted(self, listed: set[str]) -> None:
        """A streak whose run left a complete listing reds once and is dropped, never ending silently."""
        for rid, entry in _young(self.cursor.get("unreadable", {}), self.now).items():
            if rid not in listed:
                attempt = entry.get("attempt") if isinstance(entry, dict) else "unknown"
                before = Counter(self.counts)
                self.bad(rid, attempt, _Unreadable("unlisted", "streak", 0))
                self.end_line(rid, attempt, self.counts - before)
                self.cursor["unreadable"].pop(rid, None)

    def artifacts(self, rid: str, attempt: int, run: dict[str, Any], old: bool) -> bool:
        """True when the run is finished with (recorded)."""
        listing = self.get(f"/repos/{self.repo}/actions/runs/{rid}/artifacts?per_page=100", stage="artifacts")
        kept = [
            a
            for a in listing.get("artifacts", [])
            if isinstance(a, dict) and results_job(a.get("name")) and a.get("expired") is not True
        ]
        if not kept:
            listed_expired = any(
                isinstance(a, dict) and results_job(a.get("name")) and a.get("expired") is True
                for a in listing.get("artifacts", [])
            )
            return self.lost(rid, attempt, run, old, listed_expired)
        done = True
        for artifact in kept:
            done &= self.artifact(rid, attempt, artifact)
        return done

    def jobs(self, rid: str) -> list[dict[str, Any]]:
        listing = self.get(f"/repos/{self.repo}/actions/runs/{rid}/jobs?per_page=100", stage="jobs")
        return [j for j in listing.get("jobs", []) if isinstance(j, dict)]

    def uploads_finished(self, rid: str) -> bool:
        """Every uploading job is listed as completed; GitHub lists a job only once the jobs it needs have finished."""
        done = {j.get("name") for j in self.jobs(rid) if j.get("status") == "completed"}
        return {job for job, _ in ARTIFACTS.values()} <= done

    def lost(self, rid: str, attempt: int, run: dict[str, Any], old: bool, listed_expired: bool) -> bool:
        jobs = self.jobs(rid)
        wanted = dict(ARTIFACTS.values())
        uploaded = any(
            j.get("name") in wanted
            and any(
                isinstance(s, dict) and s.get("name") == wanted[j["name"]] and s.get("conclusion") == "success"
                for s in j.get("steps", [])
            )
            for j in jobs
        )
        if not uploaded:
            failed = any(
                j.get("name") in wanted
                and any(
                    isinstance(s, dict)
                    and s.get("name") == wanted[j["name"]]
                    and s.get("conclusion") in ("failure", "cancelled")
                    for s in j.get("steps", [])
                )
                for j in jobs
            )
            token = "upload_failed" if failed else "no_upload"
            self.counts[token] += 1
            if failed:
                self.lines.append(f"upload_failed run={rid} attempt={attempt}")
        elif old:
            self.counts["baselined"] += 1
        else:
            created = _parse(run.get("created_at"))
            young = created is not None and self.now - created < RETENTION - MARGIN
            token = "no_artifact" if young and not listed_expired else "expired_unseen"
            self.counts[token] += 1
            self.lines.append(f"{token} run={rid} attempt={attempt}")
        return True

    def artifact(self, rid: str, attempt: int, artifact: dict[str, Any]) -> bool:
        job = results_job(artifact["name"]) or ""
        size = artifact.get("size_in_bytes")
        if not isinstance(size, int) or size > BODY_CAP:
            self.counts["invalid"] += 1
            return True
        data = self.download(artifact.get("id"), rid)
        if data is None:
            self.counts["unsent"] += 1
            return False
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
            names = archive.namelist()
        except (zipfile.BadZipFile, ValueError):
            self.counts["invalid"] += 1
            return True
        try:
            return self.members(archive, names, rid, attempt, job)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError):
            self.counts["invalid"] += 1
            return True

    def download(self, artifact_id: Any, rid: str) -> bytes | None:
        self.gets += 1
        try:
            status, location = _fetch_redirect(
                f"https://api.github.com/repos/{self.repo}/actions/artifacts/{int(artifact_id)}/zip", self.token
            )
            if status != 302 or not location or not location.startswith("https://"):
                return None
            status, body = _fetch_body(location, BODY_CAP)
        except (OSError, TimeoutError, ValueError, TypeError):
            return None
        return body if status == 200 and len(body) <= BODY_CAP else (b"" if status == 200 else None)

    def members(self, archive: zipfile.ZipFile, names: list[str], rid: str, attempt: int, job: str) -> bool:
        if len(set(names)) != len(names) or any("/" in n and Path(n).name.startswith("telemetry-") for n in names):
            self.counts["invalid"] += 1
            return True
        if any(STATUS.fullmatch(n) for n in names):
            self.counts["producer_failed"] += 1
            return True
        routes = [(n, m.group(1)) for n in names if (m := ROUTE.fullmatch(n))]
        if not routes:
            self.counts["no_rows" if any(n.endswith(".json") and "/" not in n for n in names) else "invalid"] += 1
            return True
        done = True
        for name, route in routes:
            done &= self.document(archive, name, route, rid, attempt, job)
        return done

    def document(self, archive: zipfile.ZipFile, name: str, route: str, rid: str, attempt: int, job: str) -> bool:
        agent = registry_key(self.root, route)
        with archive.open(name) as handle:
            raw = handle.read(BODY_CAP + 1)
        try:
            doc = json.loads(raw) if len(raw) <= BODY_CAP and agent else None
        except ValueError:
            doc = None
        items = _validate(doc, rid, job, agent) if doc is not None else None
        if items is None:
            self.counts["invalid"] += 1
            return True
        self.valid += 1
        if not items:
            self.counts["empty"] += 1
            return True
        if self.dry_run:
            self.counts["would_send"] += 1
            return True
        if not self.send(items):
            self.counts["unsent"] += 1
            return False
        self.counts["sent"] += 1
        self.counts["rows"] += len(items)
        self.lines.append(f"sent run={rid} attempt={attempt} route={route}")
        return True

    def send(self, items: list[tuple[str, dict[str, Any]]]) -> bool:
        if self.stop_reason is not None:
            return False
        try:
            if self.client is None:
                self.project_ref = project_ref_home(self.root)
                if self.project_ref is None:
                    raise CaptureUnavailable("no_project_ref")
                self.state = CaptureState(Path(tempfile.mkdtemp(prefix="persona-telemetry-send-")))
                self.client = make_client(os.environ, self.state, self.budget)
                self.protocol, _ = _describe(self.client)
            _Sender(self.client, self.protocol, self.project_ref or "", time.sleep, self.sent_diag).send(
                items, "grain_conflict"
            )
        except CaptureUnavailable as exc:
            self.stop_reason = exc.reason
            return False
        except _Stop as stop:
            if stop.reason == "describe_mismatch":
                self.client, self.stop_reason = None, stop.reason
            return False
        return True


def _validate(doc: Any, rid: str, job: str, agent: str | None) -> list[tuple[str, dict[str, Any]]] | None:
    if not isinstance(doc, dict) or set(doc) != DOC_KEYS or not isinstance(doc["batches"], list):
        return None
    version = (doc["parser_version"], doc["producer_version"])
    admitted = ((PARSER_VERSION, PRODUCER_VERSION), *PREVIOUS_VERSIONS)
    if doc["producer"] != PRODUCER or type(version[0]) is not int or version not in admitted:
        return None
    order = [name for name, _ in TABLES]
    columns = dict(TABLES)
    position = -1
    items: list[tuple[str, dict[str, Any]]] = []
    for batch in doc["batches"]:
        table = batch.get("table") if isinstance(batch, dict) else None
        rows = batch.get("rows") if isinstance(batch, dict) else None
        if table not in columns or order.index(table) <= position or not isinstance(rows, list):
            return None
        position = order.index(table)
        for row in rows:
            if not isinstance(row, dict) or not set(row) <= columns[table]:
                return None
            if table == "telemetry_agents" and not _agent_bound(row, rid, job, agent):
                return None
            items.append((table, row))
    return items


def _agent_bound(row: dict[str, Any], rid: str, job: str, agent: str | None) -> bool:
    ref = str(row.get("host_run_ref") or "")
    parts = ref.split("/")
    return (
        str(row.get("workflow_run_id")) == rid
        and ref.startswith(f"gha:{rid}/")
        and len(parts) > 2
        and parts[2] == job
        and row.get("agent_type") == agent
    )


def summary(sweep: Sweep, runs: int, listing_ok: bool, cursor_present: bool) -> str:
    c = sweep.counts
    head = f"PERSONA_TELEMETRY_SEND runs={runs} " + " ".join(f"{name}={c[name]}" for name in COUNTERS)
    valid = f" valid={sweep.valid} would_send={c['would_send']}" if sweep.dry_run else ""
    listing = "complete" if listing_ok else "incomplete"
    return f"{head}{valid} listing={listing} cursor={'present' if cursor_present else 'missing'}"


def run_sweep(args: argparse.Namespace) -> int:
    now = _utcnow()
    token = os.environ.get("GH_TOKEN", "")
    if not token:
        print("PERSONA_TELEMETRY_SEND error=no_token")
        return 1
    cursor_path = Path(args.cursor)
    cursor, present = load_cursor(cursor_path, now)
    baseline_at = _parse(cursor["baseline_at"]) or now
    sweep = Sweep(args.repo, token, Path.cwd(), cursor, now, args.dry_run, Budget.start(BUDGET_S))
    runs, listing_ok = sweep.list_runs()
    try:
        sweep.repo_id = int(sweep.get(f"/repos/{args.repo}", stage="repo", counted=False)["id"])
    except (_Unreadable, KeyError, TypeError, ValueError) as exc:
        sweep.bad("none", "none", exc if isinstance(exc, _Unreadable) else _Unreadable("repo", "body", sweep.last_tries))
        runs = []
    streaks = cursor["unreadable"]
    try:
        newest = sorted(runs, key=lambda r: str(r.get("created_at")), reverse=True)
        for run in sorted(newest, key=lambda r: str(r.get("id")) not in streaks):
            sweep.act(run, baseline_at)
        if listing_ok and sweep.repo_id is not None:
            sweep.unlisted({str(r.get("id")) for r in runs} - sweep.skipped)
    finally:
        if not args.dry_run:
            save_cursor(cursor_path, cursor, now)
    if sweep.counts["baselined"]:
        print(f"::warning::{sweep.counts['baselined']} runs baselined (not sent)")
    if sweep.stop_reason:
        print(f"PERSONA_TELEMETRY_SEND stopped={sweep.stop_reason}")
    for line in sweep.lines:
        print(line)
    print(summary(sweep, len(runs), listing_ok, present))
    c = sweep.counts
    bad = c["unreadable"] + c["invalid"] + c["producer_failed"] + c["unsent"] + c["expired_unseen"]
    return 1 if bad or not listing_ok else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="telemetry_send")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--cursor", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        return run_sweep(args)
    except Exception as exc:  # noqa: BLE001 -- a fixed class token, never a traceback or message
        print(f"PERSONA_TELEMETRY_SEND error={type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
