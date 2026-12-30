#!/usr/bin/env python3
"""Alarms for the batch vehicle (Decision 254 cl.1, rec-5501): aborted full-tier runs, a stale last-green ref and, one
per rec, a Resolves-trailer rec the closure job left open (rec-7669).

Filed outside ci-rca under source full_tier_batch_alarm through scripts.rec_episode.run_episode, one class per episode
(a "class=<name>" token in context, the actions_capacity_alarm precedent). Alarm, never a gate: the workflow step is
continue-on-error. A write failure propagates (Decision 84 I-4: no outbox).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

from scripts.ci import batch_range, unclosed_trailer
from scripts.ci.deploy_gate import Git
from scripts.ops_portal.closure_gate import bound_statuses
from scripts.rec_episode import find_recs, past_refused_closes, run_episode
from scripts.rec_trailer import parse_resolves_trailer
from src.common.ducklake_reader_client import make_reader

ALARM_SOURCE = batch_range.ALARM_SOURCE
ALARM_FILE = "scripts/ci/batch_range.py"
_ABORTED_RE = re.compile(r"aborted=(\S*)")
_UNCLOSED = "trailer_unclosed"
_REC_RE = re.compile(r"(?:^|\s)rec=(rec-\d+)(?:\s|$)")
_NEXT_STEP = {
    "decided_open": "Next: docs/contracts/ci-rca-lifecycle.yaml closure_dependency.manual_route.",
    "overdue": "Next: re-run the covering run's trailer-census job (full-tier-range.yaml trailer_census.missed).",
}


_WHY = {
    "batch_aborted": (
        "A batched full-tier run timed out or was cancelled after it started, "
        "so its commits are not covered by a passed full tier (Decision 254 cl.1)."
    ),
    "last_green_stale": (
        "A non-plans-only main commit has waited longer than the freshness bound for a passed full tier (Decision 254 cl.1)."
    ),
}


def acceptance_for(cls: str, newest_aborted: Optional[str] = None) -> str:
    from scripts.ops_portal.acceptance_lint import registered_probe  # noqa: PLC0415

    if cls == "batch_aborted":
        return f"{registered_probe('full_tier_batch_alarm', '--assert-covered')} {newest_aborted}"
    return f"{registered_probe('full_tier_batch_alarm', '--assert-fresh')} {batch_range.STALE_AFTER_S // 3600}"


def _fields(cls: str, context: str, newest_aborted: Optional[str]) -> dict[str, Any]:
    title = {
        "batch_aborted": "Full-tier run aborted inside a batch: its commits are not covered by a passed full tier",
        "last_green_stale": "Last-green ref is stale: a non-plans-only commit has waited past the full-tier freshness bound",
    }[cls]
    return {
        "title": title,
        "file": ALARM_FILE,
        "status": "open",
        "source": "full_tier_batch_alarm",
        "priority": "High",
        "effort": "S",
        "risk": "low",
        "automatable": False,
        "verification_tier": "V2",
        "context": context,
        "acceptance": acceptance_for(cls, newest_aborted),
    }


def _class_matches(cls: str) -> Callable[[dict[str, Any]], bool]:
    token = re.compile(r"(?:^|\s)class=" + re.escape(cls) + r"(?:\s|$)")
    return lambda rec: token.search(rec.get("context") or "") is not None


def _aborted_set(context: str) -> set[str]:
    found = _ABORTED_RE.search(context or "")
    return {s for s in (found.group(1).split(",") if found else []) if s}


def _episode(
    cls: str,
    over: bool,
    shas: list[str],
    context: str,
    run_url: str,
    portal: Optional[Callable[[str, dict[str, Any]], Any]],
    rows: Optional[list[dict[str, Any]]],
    head: str,
    covered: bool,
) -> str:
    newest = shas[-1] if shas else None

    def build_update(existing: dict[str, Any]) -> Optional[dict[str, Any]]:
        known = _aborted_set(existing.get("context") or "")
        if cls != "batch_aborted" or not set(shas) - known:
            return None
        merged = [s for s in [*sorted(known), *shas] if s]
        merged = list(dict.fromkeys(merged))
        return {
            "context": f"class={cls} aborted={','.join(merged)} run={run_url} {_WHY[cls]}",
            "acceptance": acceptance_for(cls, newest),
        }

    def build_close(existing: dict[str, Any]) -> dict[str, Any]:
        why = (
            f"Cleared by a passed full tier at {head}"
            if covered
            else f"Cleared: the oldest uncovered commit is back inside the freshness bound at {head}"
        )
        return {"status": "closed", "resolution": f"{why} ({run_url})."}

    result = run_episode(
        source=ALARM_SOURCE,
        over_threshold=over,
        build_fields=lambda: _fields(cls, context, newest),
        build_update=build_update,
        build_close=build_close,
        sub_key=_class_matches(cls),
        sub_key_fields=("context",),
        portal_caller=portal,
        rows=rows if rows is not None else [],
    )
    return str(result["action"])


def _stale(record: dict[str, Any], covered_now: bool) -> bool:
    age = record.get("oldest_uncovered_age_s")
    aged = age is not None and age > batch_range.STALE_AFTER_S
    no_green = record.get("last_green") is None and record.get("range_status") != "unresolved"
    return not covered_now and (aged or no_green)


def act(
    record: Optional[dict[str, Any]],
    *,
    main_validate_result: str,
    plans_only: str,
    run_attempt: int,
    run_url: str,
    portal: Optional[Callable[[str, dict[str, Any]], Any]] = None,
    rows: Optional[list[dict[str, Any]]] = None,
) -> str:
    if not isinstance(record, dict) or not record.get("head"):
        print("[batch_alarm] no readable full-tier range record; nothing filed or closed")
        return "noop"
    if run_attempt > 1:
        print("[batch_alarm] re-run attempt sits outside the group; nothing filed or closed")
        return "noop"
    if record.get("alarm_fields") != "readable":
        print("[batch_alarm] alarm fields unreadable in the record; nothing filed or closed")
        return "noop"
    head = str(record["head"])
    aborted = list(record.get("aborted") or [])
    if main_validate_result == "cancelled" and head not in aborted:
        aborted.append(head)
    covered_now = main_validate_result == "success" and plans_only != "true" and record.get("range_status") != "unresolved"
    if rows is None:
        rows = find_recs(ALARM_SOURCE, status="open")
    over_aborted = bool(aborted) and not covered_now
    actions = ["none"]
    stale = _stale(record, covered_now)
    stale_context = (
        f"class=last_green_stale last_green={record.get('last_green')} oldest_uncovered={record.get('oldest_uncovered')} "
        f"age_s={record.get('oldest_uncovered_age_s')} run={run_url} {_WHY['last_green_stale']}"
    )
    with past_refused_closes() as step:
        if over_aborted or covered_now:
            context = f"class=batch_aborted aborted={','.join(aborted)} run={run_url} {_WHY['batch_aborted']}"
            with step("batch_aborted"):
                actions[0] = _episode(
                    "batch_aborted", over_aborted, aborted, context, run_url, portal, rows, head, covered_now
                )
        with step("last_green_stale"):
            if record.get("range_status") == "unresolved" and not stale:
                return "/".join(actions)
            actions.append(_episode("last_green_stale", stale, [], stale_context, run_url, portal, rows, head, covered_now))
    return "/".join(actions)


def _unclosed_fields(rec_id: str, row: Optional[dict[str, Any]], context: str) -> dict[str, Any]:
    row = row or {}
    return {
        "title": f"Merged rec left open: {rec_id} was named by a Resolves trailer and did not close",
        "file": row.get("file") or ALARM_FILE,
        "status": "open",
        "source": "full_tier_batch_alarm",
        "priority": "High",
        "effort": "S",
        "risk": "low",
        "automatable": False,
        "verification_tier": "V2",
        "tags": [tag for tag in row.get("tags") or [] if tag.startswith("ws-")],
        "context": context,
        "acceptance": _unclosed_acceptance(rec_id),
    }


def _unclosed_acceptance(rec_id: str) -> str:
    from scripts.ops_portal.acceptance_lint import registered_probe  # noqa: PLC0415

    return f"{registered_probe('full_tier_batch_alarm', '--assert-closed')} {rec_id}"


def _alarmed_rec(alarm: dict[str, Any]) -> Optional[str]:
    found = _REC_RE.search(alarm.get("context") or "")
    return found.group(1) if found else None


def _unclosed_episode(
    rec_id: str,
    row: Optional[dict[str, Any]],
    over: bool,
    context: str,
    run_url: str,
    portal: Optional[Callable[[str, dict[str, Any]], Any]],
    mine: list[dict[str, Any]],
) -> str:
    def build_close(existing: dict[str, Any]) -> dict[str, Any]:
        status = row.get("status") if row else None
        return {"status": "closed", "resolution": f"Cleared: {rec_id} reads {status} ({run_url})"}

    result = run_episode(
        source=ALARM_SOURCE,
        over_threshold=over,
        build_fields=lambda: _unclosed_fields(rec_id, row, context),
        build_update=lambda existing: None,
        build_close=build_close,
        sub_key=lambda alarm: _class_matches(_UNCLOSED)(alarm) and _alarmed_rec(alarm) == rec_id,
        sub_key_fields=("context",),
        portal_caller=portal,
        rows=mine,
    )
    return str(result["action"])


def act_unclosed(
    census_doc: Optional[dict[str, Any]],
    record: Optional[dict[str, Any]],
    head: str,
    now: float,
    run_url: str,
    portal: Optional[Callable[[str, dict[str, Any]], Any]] = None,
    rows: Optional[list[dict[str, Any]]] = None,
    reader: Any = None,
    git: Optional[Git] = None,
) -> dict[str, str]:
    """File or clear one trailer_unclosed episode per rec; returns each rec's episode action.

    Never writes to the named rec (Decision 186 cl.9).
    """
    readable = isinstance(record, dict) and bool(record.get("head"))
    if census_doc is None and not readable:
        print("[batch_alarm] no census and no range record; no rec selected this run")
        return {}
    reader = reader if reader is not None else make_reader()
    git = git or Git()
    if record is not None and readable:
        prev = record.get("prev")
    else:
        prev = (census_doc or {}).get("prev")
    if not prev:
        print("[batch_alarm] no prev to walk from; overdue leg skipped")
    open_alarms = find_recs(ALARM_SOURCE, status="open", rows=rows, reader=reader)
    mine = [r for r in open_alarms if _class_matches(_UNCLOSED)(r)]
    alarmed = [rec_id for r in mine if (rec_id := _alarmed_rec(r))]
    named = unclosed_trailer.named_ids(census_doc, git, prev, parse_resolves_trailer, head)
    recs = unclosed_trailer.rows_by_id(reader, [*named, *alarmed])
    over = {
        rec_id: (sha, "overdue")
        for rec_id, sha in unclosed_trailer.overdue(git, prev, now, parse_resolves_trailer, recs).items()
    }
    if census_doc is not None:
        for rec_id, sha in unclosed_trailer.decided_open(census_doc, head, recs).items():
            over[rec_id] = (sha, "decided_open")
    actions: dict[str, str] = {}
    with past_refused_closes() as step:
        for rec_id in dict.fromkeys([*over, *alarmed]):
            row = recs.get(rec_id)
            status = row.get("status") if row else None
            clear = status in bound_statuses() and rec_id in alarmed
            if not clear and rec_id not in over:
                continue
            sha, reason = over.get(rec_id, ("", ""))
            context = f"class={_UNCLOSED} rec={rec_id} merge={sha} reason={reason} run={run_url} {_NEXT_STEP.get(reason, '')}"
            with step(rec_id):
                actions[rec_id] = _unclosed_episode(rec_id, row, not clear, context, run_url, portal, mine)
    return actions


def _read_census() -> Optional[dict[str, Any]]:
    path = Path(tempfile.gettempdir()) / "trailer_acceptance" / "trailer_census.json"
    if not path.exists():
        print("[batch_alarm] no census artifact; nothing decided this run")
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"{path} is not a census document")
    return doc


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="batch_alarm")
    parser.add_argument("--record", required=True)
    args = parser.parse_args(argv)
    record: Optional[dict[str, Any]] = None
    try:
        loaded = json.loads(Path(args.record).read_text(encoding="utf-8"))
        record = loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError):
        record = None
    repo, run_id = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_RUN_ID", "")
    run_url = f"https://github.com/{repo}/actions/runs/{run_id}"
    errors: list[Exception] = []
    try:
        label = act(
            record,
            main_validate_result=os.environ.get("MAIN_VALIDATE_RESULT", ""),
            plans_only=os.environ.get("PLANS_ONLY", ""),
            run_attempt=int(os.environ.get("RUN_ATTEMPT", "1") or 1),
            run_url=run_url,
        )
        print(f"[batch_alarm] {label}")
    except Exception as exc:
        errors.append(exc)
    try:
        unclosed = act_unclosed(_read_census(), record, os.environ.get("GITHUB_SHA", ""), time.time(), run_url)
        print(f"[batch_alarm] unclosed {unclosed}")
    except Exception as exc:
        errors.append(exc)
    if errors:
        for later in errors[1:]:
            print(f"[batch_alarm] also failed: {later!r}", file=sys.stderr)
        raise errors[0]
    return 0


if __name__ == "__main__":
    sys.exit(main())
