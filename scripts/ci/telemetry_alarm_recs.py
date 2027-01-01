#!/usr/bin/env python3
"""Record each telemetry alarm as one Critical recommendation, for a session to find the root cause (rec-6855).

record reads the alarms under the given name prefixes and, for each whose state changed inside LOOKBACK, its history of
changes into ALARM. A change later than every time a rec of that alarm already lists is new: it files the alarm's rec or is
added to the open one, whose list keeps the KEPT before its newest time. An alarm that is in ALARM with no open rec is filed
too. The recs are the only state, so a missed run, a failed write or a repeat is settled by the next run. Nothing closes a
rec here.

--assert-settled NAME, the acceptance of its rec, exits 0 when the alarm has been OK for QUIET and its newest rec holds a
ROOT CAUSE line, 1 when the quiet time or that line is missing, 2 when the alarm or its rec cannot be read or is not found:
with either gone nothing was measured, and an empty store answer must not read as a verdict on the work.

The log is public: it carries alarm names, times, counts and an error's class or AWS code, never its text (Decision 290 cl.2).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from scripts.ci.unexpected_drift import _aws
from scripts.rec_episode import run_episode
from scripts.telemetry_verify.quiet import logging_silenced

SOURCE = "telemetry_verify"
MODULE_FILE = "scripts/ci/telemetry_alarm_recs.py"
LOOKBACK = timedelta(days=14)
QUIET = timedelta(hours=24)
KEPT = timedelta(days=30)
_AWS_CODE = re.compile(r"An error occurred \(([A-Za-z.]{1,60})\)")
_HEADER = re.compile(r"^alarm=(\S+) function=(\S+) times=(\S+)$", re.MULTILINE)
# The length floor keeps a placeholder ("ROOT CAUSE: TBD") from settling the rec; _NOTE tells the session.
_ROOT_CAUSE = re.compile(r"^ROOT CAUSE: \S.{20,}$", re.MULTILINE)
_NOTE = (
    "This telemetry alarm fired, so telemetry capture or its read path may be failing. Find the root cause in a project "
    "session, whose AWS reads the session proxy signs: read the alarm's metric around each time above and, when a function "
    "is named, its log group /aws/lambda/<function>, which keeps 14 days. Fix the cause and the gap that let it through. "
    "A quiet alarm alone does not settle this: add a line here that starts with ROOT CAUSE: and names, "
    "in a full sentence, the cause and its fix. "
    "Times are UTC, newest last, and the check that filed this adds new ones, so leave the first line as it is. Keep log "
    "lines, caller names and transcript text off GitHub and out of this rec."
)

Aws = Callable[[Sequence[str]], dict[str, Any]]


class ReadFailed(RuntimeError):
    """An AWS read that gave no answer; its text is a class or code that may be printed."""


def aws_cli(args: Sequence[str]) -> dict[str, Any]:
    # unexpected_drift's runner, so this module adds no aws command line of its own (rec-5816); the job's timeout bounds it.
    try:
        return json.loads(_aws(*args, "--output", "json"))
    except subprocess.CalledProcessError as exc:
        code = _AWS_CODE.search(exc.stderr)
        raise ReadFailed(code.group(1) if code else f"exit_{exc.returncode}") from None


def _class(exc: Exception) -> str:
    return str(exc) if isinstance(exc, ReadFailed) else type(exc).__name__


def _instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc).replace(microsecond=0)


def _z(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def read_alarms(aws: Aws, prefixes: Sequence[str]) -> list[dict[str, Any]]:
    """Every alarm under each prefix; a prefix that names none is a failed read, never an empty pass."""
    found: dict[str, dict[str, Any]] = {}
    for prefix in prefixes:
        alarms = aws(["cloudwatch", "describe-alarms", "--alarm-name-prefix", prefix]).get("MetricAlarms") or []
        if not alarms:
            raise ReadFailed("no_alarm_under_a_prefix")
        found.update({a["AlarmName"]: a for a in alarms})
    return [found[name] for name in sorted(found)]


def alarm_times(aws: Aws, name: str, now: datetime) -> list[datetime]:
    items = aws(
        ["cloudwatch", "describe-alarm-history", "--alarm-name", name, "--history-item-type", "StateUpdate"]
        + ["--start-date", _z(now - LOOKBACK), "--end-date", _z(now)]
    )["AlarmHistoryItems"]
    into = [i for i in items if json.loads(i["HistoryData"])["newState"]["stateValue"] == "ALARM"]
    return sorted({_instant(i["Timestamp"]) for i in into})


def function_of(alarm: dict[str, Any]) -> str:
    metrics = [alarm, *((m.get("MetricStat") or {}).get("Metric") or {} for m in alarm.get("Metrics") or [])]
    names = {d["Value"] for m in metrics for d in m.get("Dimensions") or [] if d["Name"] == "FunctionName"}
    return names.pop() if len(names) == 1 else "none"


def _listed(rec: dict[str, Any], name: str) -> Optional[list[str]]:
    """The times a rec of this alarm lists, None when the rec is another alarm's."""
    header = _HEADER.search(rec.get("context") or "")
    return header.group(3).split(",") if header and header.group(1) == name else None


def _number(rec_id: str) -> int:
    return int(rec_id.split("-")[1])


def _header(name: str, function: str, times: Sequence[str]) -> str:
    kept = [z for z in times if _instant(z) >= _instant(times[-1]) - KEPT]
    return f"alarm={name} function={function} times={','.join(kept)}"


def acceptance_for(name: str) -> str:
    from scripts.ops_portal.acceptance_lint import registered_probe  # noqa: PLC0415

    return f"{registered_probe(SOURCE, '--assert-settled')} {name}"


def build_fields(
    name: str, function: str, times: Sequence[str], earlier: Sequence[str], tags: Sequence[str]
) -> dict[str, Any]:
    again = f"\nEarlier recs of this alarm: {', '.join(earlier)}." if earlier else ""
    return {
        "title": f"Telemetry alarm fired: {name}",
        "file": MODULE_FILE,
        "status": "open",
        "source": "telemetry_verify",  # SOURCE as a literal: check_source_registry reads only that form
        "priority": "Critical",
        "effort": "M",
        "risk": "medium",
        "automatable": False,
        "verification_tier": "V3",
        "tags": ["telemetry-alarm", *tags],
        "context": f"{_header(name, function, times)}\n{_NOTE}{again}",
        "acceptance": acceptance_for(name),
    }


def record_one(
    alarm: dict[str, Any],
    times: list[datetime],
    rows: list[dict[str, Any]],
    tags: Sequence[str],
    portal: Optional[Callable[[str, dict[str, Any]], Any]] = None,
) -> tuple[str, list[str]]:
    """(action, the times this run added) for one alarm."""
    name, function = alarm["AlarmName"], function_of(alarm)
    mine = {r["id"]: (r, listed) for r in rows if (listed := _listed(r, name)) is not None}
    last = max((t for _, listed in mine.values() for t in listed), default="")
    new = [z for t in times if (z := _z(t)) > last]
    is_open = any(r["status"] == "open" for r, _ in mine.values())
    if not new and alarm["StateValue"] == "ALARM" and not is_open:
        new = [_z(_instant(alarm["StateTransitionedTimestamp"]))]
    if not new:
        return "none", []

    def build_update(existing: dict[str, Any]) -> dict[str, Any]:
        header = _header(name, function, [*(_listed(existing, name) or []), *new])
        return {"context": _HEADER.sub(lambda _: header, existing["context"], count=1)}

    result = run_episode(
        source=SOURCE,
        over_threshold=True,
        build_fields=lambda: build_fields(name, function, new, sorted(mine, key=_number)[-3:], tags),
        build_update=build_update,
        build_close=lambda existing: {},
        sub_key=lambda rec: rec["id"] in mine,
        sub_key_fields=("context",),
        portal_caller=portal,
        rows=rows,
    )
    return str(result["action"]), new


def _rows() -> list[dict[str, Any]]:
    from src.common.ducklake_reader_client import make_reader  # noqa: PLC0415

    return make_reader().current_state("ops_recommendations", row_filter=f"source = '{SOURCE}'")


def record(
    prefixes: Sequence[str],
    tags: Sequence[str],
    now: datetime,
    aws: Aws = aws_cli,
    read_rows: Optional[Callable[[], list[dict[str, Any]]]] = None,
    portal: Optional[Callable[[str, dict[str, Any]], Any]] = None,
) -> int:
    step = "alarms"
    try:
        alarms = read_alarms(aws, prefixes)
        changed = [
            a for a in alarms if a["StateValue"] == "ALARM" or _instant(a["StateTransitionedTimestamp"]) > now - LOOKBACK
        ]
        step = "history"
        times = {a["AlarmName"]: alarm_times(aws, a["AlarmName"], now) for a in changed}
        step = "recs"
        rows = (read_rows or _rows)()
    except Exception as exc:  # noqa: BLE001 -- the class or code alone is printed
        print(f"TELEMETRY-ALARMS status=unreadable read={step} class={_class(exc)}")
        return 1
    failed = 0
    for alarm in changed:
        name = alarm["AlarmName"]
        try:
            action, new = record_one(alarm, times[name], rows, tags, portal)
        except Exception as exc:  # noqa: BLE001 -- the class alone is printed; the next run tries again
            failed += 1
            print(f"TELEMETRY-ALARM alarm={name} action=failed class={type(exc).__name__}")
            continue
        if action != "none":
            print(f"TELEMETRY-ALARM alarm={name} action={action} times={','.join(new)}")
    fired = sum(bool(t) for t in times.values())
    print(f"TELEMETRY-ALARMS status={'failed' if failed else 'ok'} alarms={len(alarms)} fired={fired} failed={failed}")
    return 1 if failed else 0


def assert_settled(
    name: str, now: datetime, aws: Aws = aws_cli, read_rows: Optional[Callable[[], list[dict[str, Any]]]] = None
) -> int:
    try:
        (alarm,) = aws(["cloudwatch", "describe-alarms", "--alarm-names", name])["MetricAlarms"]
        since = _instant(alarm["StateTransitionedTimestamp"])
        newest = max((r for r in (read_rows or _rows)() if _listed(r, name)), key=lambda r: _number(r["id"]))
    except Exception as exc:  # noqa: BLE001
        print(f"UNMEASURABLE class={_class(exc)}")
        return 2
    quiet = alarm["StateValue"] == "OK" and since <= now - QUIET
    found = _ROOT_CAUSE.search(newest["context"]) is not None
    print(f"alarm={name} state={alarm['StateValue']} since={_z(since)} quiet={quiet} rec={newest['id']} root_cause={found}")
    return 0 if quiet and found else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Record telemetry alarms as recommendations.")
    parser.add_argument("--name-prefix", action="append", default=[], help="alarm name prefix to record (repeatable)")
    parser.add_argument("--tag", action="append", default=[], help="tag for a filed rec (repeatable)")
    parser.add_argument("--assert-settled", metavar="ALARM", default=None, help="check one alarm and its rec; files nothing")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    with logging_silenced():
        if args.assert_settled:
            return assert_settled(args.assert_settled, now)
        if not args.name_prefix:
            parser.error("--name-prefix or --assert-settled is required")
        return record(args.name_prefix, args.tag, now)


if __name__ == "__main__":
    sys.exit(main())
