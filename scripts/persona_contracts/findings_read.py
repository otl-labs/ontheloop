"""Read-only multi-run read of telemetry_persona_findings for a UTC day window, over both lanes (rec-5742; Decision 199 cl.1).

in_session: the persona run listing and the masked content reader's last-rows verb, project_result over the persona run's
final text. actions: the verdict App's check runs on the heads of the window's persona-verdict workflow
runs, project_result over the findings line (scripts.personas.findings_record). Prints typed rows and gaps as JSON lines,
never text; it writes nothing and imports no writer. Exit 0 on success, 1 on a typed error line.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, NamedTuple

from scripts.persona_contracts import ROOT, load_index
from scripts.persona_contracts.findings import BLOCK_MARKER, LISTS, FindingRow, RunIdentity, project_result
from scripts.persona_contracts.github_reads import each
from scripts.personas import findings_record, resolve_pr
from scripts.session import merge_checks

DEFAULT_REPO = "otl-labs/ontheloop"
WORKFLOW = "persona-verdict.yml"
TITLE = re.compile(r"^persona-verdict pull_request(?:_target)? ([0-9a-f]{40})$")
PER_PAGE = 100
MAX_PAGES = 50
RESULT_CAP = 1000
MAX_FETCH = 4
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # pragma: allowlist secret
LAST_ROWS_SESSIONS = 50  # the most sessions one transcript_last_rows_masked call takes
BUSY_WAITS_S = (5.0, 15.0, 45.0)
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CHECK_PREFIX = "persona-verdict/"
RESCOUT_TITLE = "re-scout required"
Named = Callable[..., list[dict[str, Any]]]
Get = Callable[[str], tuple[int, bytes]]


class ReadError(RuntimeError):
    """A typed read failure; its message is one fixed class word, never a body, token or value."""


def _registry_keys() -> dict[str, str]:
    """persona id -> registry key for the personas the relation covers."""
    return {r.persona: r.registry_key for r in load_index().personas if r.persona in LISTS}


def _days(day_from: str, day_to: str) -> list[str]:
    start, end = date.fromisoformat(day_from), date.fromisoformat(day_to)
    return [(start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def decode_entry(text: str) -> str:
    """The text of a stored entry: a JSON object's string values joined by newlines, else the text itself."""
    try:
        doc = json.loads(text)
    except ValueError:
        return text
    return "\n".join(_strings(doc)) if isinstance(doc, (dict, list)) else text


class FinalText(NamedTuple):
    """One run's final answer: the decoded text, the event it came from, and whether the reader named conflicts."""

    text: str | None
    event_id: str | None
    conflicted: bool


def _busy_retried(call: Callable[[], Any]) -> Any:
    """call(), waiting while the reader is busy. The reader client is reached through telemetry_content, and its busy
    class is told by name: this grader imports only modules the executor boundary protects."""
    from scripts import telemetry_content

    for wait in (*BUSY_WAITS_S, None):
        try:
            return call()
        except telemetry_content.ReaderInvokeError as exc:
            if type(exc).__name__ != "ReaderBusyError":
                raise
            if wait is not None:
                time.sleep(wait)
    raise ReadError("reader_busy")


def session_day(session_id: str) -> date:
    """The UTC day of a session id's ULID time prefix (pinned to identity.decode_time_prefix by a test)."""
    millis = 0
    for char in session_id[:10].upper():
        millis = millis * 32 + CROCKFORD.index(char)
    return datetime.fromtimestamp(millis / 1000, UTC).date()


def _final_of(content: Any, session: dict[str, Any]) -> FinalText:
    """The newest served row holding a result block, else the oldest one looked at; an elided row is read whole first."""
    from scripts.telemetry_content import HashMismatch, fetch_row

    conflicted = bool(session["conflicts"])
    last = FinalText(None, None, conflicted)
    for row in reversed(session["rows"]):
        text = row["text"] or ""
        if row["elided_bytes"]:
            text, _env = _busy_retried(
                lambda row=row: fetch_row(
                    content, row["session_id"], row["producer"], row["event_id"], int(row["parser_version"])
                )
            )
        elif row["text"] is not None and sha256(text.encode("utf-8")).hexdigest() != row["masked_sha256"]:
            raise HashMismatch("masked_sha256 mismatch")
        last = FinalText(decode_entry(text), str(row["event_id"]), conflicted)
        if BLOCK_MARKER in str(last.text):
            break
    return last


def _last_rows(content: Any, ids: list[str]) -> list[dict[str, Any]]:
    """The verb's answers for *ids*; a call too large is halved and never sent again as it was (Decision 215 cl.6)."""
    from scripts import telemetry_content

    try:
        (env,) = _busy_retried(
            lambda: content.named("transcript_last_rows_masked", session_ids=ids, last_rows=MAX_FETCH),
        )
    except telemetry_content.ResponseTooLargeError:
        if len(ids) == 1:
            raise ReadError("too_large") from None
        half = len(ids) // 2
        return _last_rows(content, ids[:half]) + _last_rows(content, ids[half:])
    return [env]


def final_texts(content: Any, session_ids: list[str]) -> dict[str, FinalText]:
    """Each asked run's final answer, one content call per 50 sessions of one UTC day (the id's time prefix)."""
    days: dict[date, list[str]] = {}
    for session_id in dict.fromkeys(session_ids):
        days.setdefault(session_day(session_id), []).append(session_id)
    out: dict[str, FinalText] = {}
    for day in sorted(days):
        pending = days[day]
        while pending:
            batch, pending = pending[:LAST_ROWS_SESSIONS], pending[LAST_ROWS_SESSIONS:]
            unserved: list[str] = []
            for env in _last_rows(content, batch):
                if env["not_found"]:
                    raise ReadError("session_not_found")
                for session in env["sessions"]:
                    out[session["session_id"]] = _final_of(content, session)
                unserved += env["unserved"]
            if any(i not in out and i not in unserved for i in batch):
                raise ReadError("session_unanswered")
            if not any(i in out for i in batch):
                raise ReadError("no_progress")
            pending = unserved + pending
    return out


def in_session_runs(named: Named, key: str, day: str) -> list[dict[str, Any]]:
    """One persona's in-session runs of one UTC day, each agent_run_id once: one listing call per persona-day.

    claude_code is the in-session producer: Actions runs are litellm ones.
    """
    listed = _busy_retried(lambda: named("persona_runs_window", persona=key, day_from=day, day_to=day))
    runs: dict[str, dict[str, Any]] = {}
    for row in listed:
        if row["producer"] == "claude_code":
            runs.setdefault(str(row["agent_run_id"]), row)
    return list(runs.values())


FINGERPRINT_LINE = re.compile(r"scout_input_fingerprint=(v[0-9]+:[0-9a-f]{64})")


def printed_fingerprint(text: str | None) -> str | None:
    """The last scout_input_fingerprint= value printed in a final text (the plan_fingerprint CLI's line), else None."""
    found = FINGERPRINT_LINE.findall(text or "")
    return found[-1] if found else None


SUBJECT_SHA_LINE = re.compile(r"^scout_subject_sha=([0-9a-f]{40})$", re.MULTILINE)
SUBJECT_DIRTY_LINE = re.compile(r"^scout_subject_dirty=(true|false)$", re.MULTILINE)


def printed_subject(text: str | None) -> tuple[str, bool] | None:
    """The last (scout_subject_sha, scout_subject_dirty) pair printed in a final text, None unless both lines are present."""
    shas = SUBJECT_SHA_LINE.findall(text or "")
    dirty = SUBJECT_DIRTY_LINE.findall(text or "")
    return (shas[-1], dirty[-1] == "true") if shas and dirty else None


def read_in_session(named: Named, content: Any, day_from: str, day_to: str, persona: str | None = None) -> list[FindingRow]:
    return read_in_session_subjects(named, content, day_from, day_to, persona)[0]


def read_in_session_subjects(
    named: Named, content: Any, day_from: str, day_to: str, persona: str | None = None
) -> tuple[list[FindingRow], dict[str, str]]:
    """The in-session rows plus {agent_run_id: the scout-input fingerprint printed in that run's final text}.

    *persona* is one registry key; None reads every persona the relation covers.
    """
    keys = [persona] if persona else sorted(set(_registry_keys().values()))
    listed: dict[str, dict[str, Any]] = {}
    for day in _days(day_from, day_to):
        for key in keys:
            for row in in_session_runs(named, key, day):
                listed.setdefault(str(row["agent_run_id"]), row)
    texts = final_texts(content, [str(r["session_id"]) for r in listed.values() if r["transcript_row_count"]])
    out: list[FindingRow] = []
    subjects: dict[str, str] = {}
    conflicted = 0
    for run, row in listed.items():
        final = texts.get(str(row["session_id"]), FinalText(None, None, False))
        conflicted += bool(row.get("derivation_conflicted") or final.conflicted)
        identity = RunIdentity(
            str(row["tenant_id"]),
            str(row["project_id"]),
            run,
            str(row["persona"]),
            row.get("definition_sha256"),
            "in_session",
            run_ref=str(row["entity_ref"]),
            served_model=row.get("model") or None,
        )
        rows = project_result(identity, text=final.text, source_event_id=final.event_id)
        subject = printed_subject(final.text)
        if subject is not None:
            rows = [dataclasses.replace(r, subject_sha=subject[0], subject_dirty=subject[1]) for r in rows]
        out += rows
        printed = printed_fingerprint(final.text)
        if printed is not None:
            subjects[run] = printed
    if conflicted:
        print(f"conflicted_runs={conflicted}", file=sys.stderr)
    return out, subjects


def verdict_app_id(root: Path = ROOT) -> int:
    """gates.verdict_app.app_id of origin/main (Decision 271 cl.1), never the working tree."""
    done = subprocess.run(
        ["git", "show", "origin/main:docs/contracts/project-configuration.yaml"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    value = merge_checks.verdict_app_id(done.stdout) if done.returncode == 0 else None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ReadError("no_verdict_app")
    return value


def _paged(get: Get, path: str, key: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    sep = "&" if "?" in path else "?"
    for page in range(1, MAX_PAGES + 1):
        status, raw = get(f"{path}{sep}per_page={PER_PAGE}&page={page}")
        if status != 200:
            raise ReadError("rate_limited" if status in (403, 429) else f"http_{status}")
        try:
            chunk = json.loads(raw).get(key)
        except (ValueError, AttributeError):
            raise ReadError("bad_shape") from None
        if not isinstance(chunk, list):
            raise ReadError("bad_shape")
        rows += [r for r in chunk if isinstance(r, dict)]
        if len(chunk) < PER_PAGE:
            return rows
    raise ReadError("listing_not_complete")


def _record_rows(registry: dict[str, str], head: str, record: dict[str, Any]) -> list[FindingRow]:
    route = str(record.get("route"))
    key = registry.get(route)
    if key is None or record.get("head_sha") != head or not isinstance(record.get("run_ref"), str):
        return []
    digest = record.get("definition_sha256")
    model = record.get("served_model")
    identity = RunIdentity(
        None,
        None,
        None,
        key,
        digest if isinstance(digest, str) and HEX64.match(digest) else None,
        "actions",
        run_ref=record["run_ref"],
        served_model=model if isinstance(model, str) and model else None,
    )
    failure = record.get("failure_id")
    result = record.get("result")
    return project_result(
        identity,
        result=result if isinstance(result, dict) else None,
        subject_sha=head,
        run_outcome=record.get("run_outcome") if record.get("run_outcome") in findings_record.RUN_OUTCOMES else None,
        failure_id=failure if isinstance(failure, str) else None,
    )


def _best_records(checks: list[dict[str, Any]], head: str) -> dict[str, tuple[int, dict[str, Any] | None, str]]:
    """One entry per run_ref (highest check id) for the head's verdict-App checks; a record-less route keys as gap:<route>."""
    best: dict[str, tuple[int, dict[str, Any] | None, str]] = {}
    for check in checks:
        output = check.get("output") or {}
        record = findings_record.parse(str(output.get("text") or ""))
        route = str(check["name"])[len(CHECK_PREFIX) :]
        if record is not None and (record.get("route") != route or record.get("head_sha") != head):
            record = None
        if record is None or not isinstance(record.get("run_ref"), str):
            title = str(output.get("title") or "")
            reason = "carried" if "carried from" in title else "rescout_required" if title == RESCOUT_TITLE else "no_record"
            if f"gap:{route}" not in best or check["id"] > best[f"gap:{route}"][0]:
                best[f"gap:{route}"] = (check["id"], None, reason)
            continue
        ref = str(record["run_ref"])
        if ref not in best or check["id"] > best[ref][0]:
            best[ref] = (check["id"], record, "")
    return best


def _head_result(
    registry: dict[str, str], head: str, checks: list[dict[str, Any]]
) -> tuple[list[FindingRow], list[dict[str, str]]]:
    best = _best_records(checks, head)
    covered = {str(rec.get("route")) for _cid, rec, _why in best.values() if rec is not None}
    rows: list[FindingRow] = []
    gaps: list[dict[str, str]] = []
    for ref, (_cid, record, reason) in sorted(best.items()):
        if record is None:
            if ref[len("gap:") :] not in covered:
                gaps.append({"head_sha": head, "route": ref[len("gap:") :], "reason": reason})
            continue
        built = _record_rows(registry, head, record)
        rows += built
        if not built:
            gaps.append({"head_sha": head, "route": str(record.get("route")), "reason": "no_record"})
    return rows, gaps


def day_runs(get: Get, repo: str, day: str) -> list[dict[str, Any]]:
    """Every persona-verdict.yml run created on one UTC day; a listing that cannot be read whole is listing_not_complete."""
    path = f"/repos/{repo}/actions/workflows/{WORKFLOW}/runs?created={day}"
    rows: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        status, raw = get(f"{path}&per_page={PER_PAGE}&page={page}")
        if status != 200:
            raise ReadError("rate_limited" if status in (403, 429) else f"http_{status}")
        try:
            doc = json.loads(raw)
            chunk, total = doc.get("workflow_runs"), doc.get("total_count")
        except (ValueError, AttributeError):
            raise ReadError("bad_shape") from None
        if not isinstance(chunk, list):
            raise ReadError("bad_shape")
        rows += [r for r in chunk if isinstance(r, dict)]
        if len(rows) >= RESULT_CAP or (isinstance(total, int) and total > RESULT_CAP):
            raise ReadError("listing_not_complete")
        if len(chunk) < PER_PAGE:
            if isinstance(total, int) and total > len(rows):
                raise ReadError("listing_not_complete")
            return rows
    raise ReadError("listing_not_complete")


def listed_heads(get: Get, repo: str, day_from: str, day_to: str) -> dict[str, str]:
    """head sha -> conclusion of the window's persona-verdict runs ('cancelled' only when every run of it was)."""
    heads: dict[str, str] = {}
    for day in _days(day_from, day_to):
        for run in day_runs(get, repo, day):
            match = TITLE.match(str(run.get("display_title")))
            if match:
                sha, conclusion = match.group(1), str(run.get("conclusion"))
                heads[sha] = conclusion if heads.get(sha, "cancelled") == "cancelled" else heads[sha]
    return heads


def read_actions(
    get: Get, repo: str, app_id: int, day_from: str, day_to: str, only: set[str] | None = None
) -> tuple[list[FindingRow], list[dict[str, str]]]:
    """The verdict App's rows and gaps per listed head; *only* limits the heads whose checks are read."""
    registry = _registry_keys()
    listed = listed_heads(get, repo, day_from, day_to)
    heads = sorted((h, c) for h, c in listed.items() if only is None or h in only)

    def head_checks(head: str) -> list[dict[str, Any]]:
        return [
            c
            for c in _paged(get, f"/repos/{repo}/commits/{head}/check-runs?filter=all", "check_runs")
            if (c.get("app") or {}).get("id") == app_id
            and str(c.get("name")).startswith(CHECK_PREFIX)
            and type(c.get("id")) is int
        ]

    rows: list[FindingRow] = []
    gaps: list[dict[str, str]] = []
    for (head, conclusion), checks in zip(heads, each(head_checks, [h for h, _c in heads]), strict=True):
        if not checks and conclusion == "cancelled":
            gaps.append({"head_sha": head, "route": "", "reason": "cancelled"})
        head_rows, head_gaps = _head_result(registry, head, checks)
        rows += head_rows
        gaps += head_gaps
    return rows, gaps


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="findings_read", description=__doc__.splitlines()[0])
    parser.add_argument("--day-from", required=True)
    parser.add_argument("--day-to", required=True)
    parser.add_argument("--lane", choices=["both", "in_session", "actions"], default="both")
    parser.add_argument("--profile", default=None)
    return parser


def _github_get(path: str) -> tuple[int, bytes]:
    return resolve_pr.request("GET", path, os.environ.get("GH_TOKEN"))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _days(args.day_from, args.day_to)
        rows: list[FindingRow] = []
        gaps: list[dict[str, str]] = []
        if args.lane in ("both", "in_session"):
            from scripts.telemetry_capture import read_route

            rows += read_in_session(
                read_route.make_routed_reader(args.profile).named,
                read_route.content_reader(args.profile),
                args.day_from,
                args.day_to,
            )
        if args.lane in ("both", "actions"):
            actions, gaps = read_actions(
                _github_get, os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO), verdict_app_id(), args.day_from, args.day_to
            )
            rows += actions
    except ReadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 -- the error line names a class, never a message, URL or value
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    for row in rows:
        print(json.dumps(dataclasses.asdict(row), default=str))
    for gap in gaps:
        print(json.dumps({"gap": gap}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
