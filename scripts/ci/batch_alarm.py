#!/usr/bin/env python3
"""Alarms for the batch vehicle (Decision 254 cl.1, rec-5501): aborted full-tier runs and a stale last-green ref.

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
from pathlib import Path
from typing import Any, Callable, Optional

from scripts.ci import batch_range
from scripts.rec_episode import find_recs, past_refused_closes, run_episode

ALARM_SOURCE = batch_range.ALARM_SOURCE
ALARM_FILE = "scripts/ci/batch_range.py"
_ABORTED_RE = re.compile(r"aborted=(\S*)")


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
    label = act(
        record,
        main_validate_result=os.environ.get("MAIN_VALIDATE_RESULT", ""),
        plans_only=os.environ.get("PLANS_ONLY", ""),
        run_attempt=int(os.environ.get("RUN_ATTEMPT", "1") or 1),
        run_url=f"https://github.com/{repo}/actions/runs/{run_id}",
    )
    print(f"[batch_alarm] {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
