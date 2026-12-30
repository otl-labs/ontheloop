#!/usr/bin/env python3
"""Recs a Resolves trailer named that the trailer-closure job left open (rec-7669).

A build ends once its merge is read back, so a refused or missed closure has to surface as a filed fact. This module
selects those recs (scripts.ci.batch_alarm files one alarm per rec), answers the alarm's acceptance probe
(--assert-closed) and reconciles one UTC day of trailers (reconcile). The reader and git are injected; a reader error
raises (Decision 155 cl.3).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional

from scripts.ci import batch_range, trailer_range
from scripts.ci.deploy_gate import Git
from scripts.ops_portal.closing_record_gate import AWAITING_PROOF_TAG
from scripts.ops_portal.closure_gate import bound_statuses
from scripts.rec_episode import find_recs
from scripts.rec_trailer import parse_resolves_trailer
from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader

# A chosen grace period past the longest merge-to-covering-run-end seen, not a derived bound.
OVERDUE_AFTER_S = 14400
LOOKBACK = 200
_IDS_PER_READ = 50
_UNSETTLED = frozenset({"open", "failed"})

ParseTrailer = Callable[[str], list[str]]


def rows_by_id(reader: Any, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    wanted = list(dict.fromkeys(ids))
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(wanted), _IDS_PER_READ):
        rows, _missing = fetch_recs_by_ids(reader, wanted[start : start + _IDS_PER_READ])
        found.update({row["id"]: row for row in rows})
    return found


def _awaiting_proof(row: Optional[dict[str, Any]]) -> bool:
    return row is not None and AWAITING_PROOF_TAG in (row.get("tags") or [])


def _decided(census_doc: dict[str, Any], head: str) -> tuple[dict[str, str], dict[str, str]]:
    """(recs the close step was to decide, recs it held as UNREADABLE), each id mapped to its closing sha."""
    groups = trailer_range.close_groups(census_doc, head, announce=False)
    decided = {rec_id: sha for sha, group in groups for rec_id in group}
    held: dict[str, str] = {}
    if census_doc.get("covers", True) is None:
        shas = {e["rec_id"]: e.get("closing_sha") for e in census_doc.get("entries") or [] if isinstance(e, dict)}
        held = {rec_id: shas.get(rec_id) or head for rec_id in census_doc.get("ids") or [] if rec_id not in decided}
    return decided, held


def decided_open(census_doc: dict[str, Any], head: str, rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Recs this run was to decide that still read open (or are not returned), and every UNREADABLE-held rec."""
    decided, held = _decided(census_doc, head)
    left: dict[str, str] = {}
    for rec_id, sha in decided.items():
        row = rows.get(rec_id)
        if row is None or (row.get("status") in _UNSETTLED and not _awaiting_proof(row)):
            left[rec_id] = sha
    left.update({rec_id: sha for rec_id, sha in held.items() if not _awaiting_proof(rows.get(rec_id))})
    return left


def _merges(git: Git, rev: str, parse_trailer: ParseTrailer, *limits: str) -> list[tuple[str, int, list[str]]]:
    """First-parent commits of `rev`, newest first, as (sha, committer time, trailer ids)."""
    out = git.out("log", "--first-parent", *limits, "--format=%x01%H%x02%ct%x02%B", rev, "--")
    merges = []
    for block in out.split("\x01")[1:]:
        sha, committed, message = (block.split("\x02", 2) + [""])[:3]
        merges.append((sha, int(committed), parse_trailer(message)))
    return merges


def overdue(
    git: Git,
    prev: Optional[str],
    now: float,
    parse_trailer: ParseTrailer,
    rows: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Recs still open more than OVERDUE_AFTER_S after a merge at or before `prev`, mapped to the newest such merge."""
    if not prev:
        return {}
    late: dict[str, str] = {}
    for sha, committed, ids in _merges(git, prev, parse_trailer, "-n", str(LOOKBACK)):
        if now - committed <= OVERDUE_AFTER_S:
            continue
        for rec_id in ids:
            row = rows.get(rec_id)
            if row is not None and row.get("status") in _UNSETTLED and not _awaiting_proof(row):
                late.setdefault(rec_id, sha)
    return late


def named_ids(
    census_doc: Optional[dict[str, Any]],
    git: Git,
    prev: Optional[str],
    parse_trailer: ParseTrailer,
    head: str = "",
) -> list[str]:
    """Every id decided_open and overdue need a row for."""
    ids: list[str] = []
    if census_doc is not None:
        for leg in _decided(census_doc, head):
            ids.extend(leg)
    if prev:
        for _sha, _committed, merged in _merges(git, prev, parse_trailer, "-n", str(LOOKBACK)):
            ids.extend(merged)
    return list(dict.fromkeys(ids))


def assert_closed(rec_id: str, reader: Any) -> bool:
    row = rows_by_id(reader, [rec_id]).get(rec_id)
    return row is not None and row.get("status") in bound_statuses()


def reconcile(day: date, git: Git, reader: Any, parse_trailer: ParseTrailer = parse_resolves_trailer) -> int:
    """Account for every rec named by a trailer merged on `day` (UTC); returns the unaccounted count."""
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    merged_in: dict[str, str] = {}
    for sha, committed, ids in _merges(git, "origin/main", parse_trailer, f"--since={int(start.timestamp())}"):
        if start.timestamp() <= committed < end.timestamp():
            for rec_id in ids:
                merged_in.setdefault(rec_id, sha)
    rows = rows_by_id(reader, merged_in)
    alarms = find_recs(batch_range.ALARM_SOURCE, status="open", reader=reader)
    alarmed_ids = {token for alarm in alarms for token in (alarm.get("context") or "").split() if token.startswith("rec=")}
    closed = alarmed = awaiting = 0
    unaccounted: list[str] = []
    for rec_id in merged_in:
        row = rows.get(rec_id)
        status = row.get("status") if row else None
        if status in bound_statuses():
            closed += 1
        elif status == "open" and _awaiting_proof(row):
            awaiting += 1
        elif status in _UNSETTLED and f"rec={rec_id}" in alarmed_ids:
            alarmed += 1
        else:
            unaccounted.append(rec_id)
    print(
        f"RECONCILE day={day.isoformat()} named={len(merged_in)} closed={closed} alarmed={alarmed} "
        f"awaiting_proof={awaiting} unaccounted={len(unaccounted)}"
    )
    for rec_id in unaccounted:
        print(f"UNACCOUNTED {rec_id} {merged_in[rec_id]}")
    return len(unaccounted)


def main(argv: Optional[list[str]] = None, *, reader: Any = None, git: Optional[Git] = None) -> int:
    parser = argparse.ArgumentParser(prog="unclosed_trailer")
    parser.add_argument("--assert-closed", metavar="REC")
    sub = parser.add_subparsers(dest="cmd")
    rec_cmd = sub.add_parser("reconcile")
    rec_cmd.add_argument("--day", required=True, type=date.fromisoformat)
    args = parser.parse_args(argv)
    if args.assert_closed:
        try:
            ok = assert_closed(args.assert_closed, reader or make_reader())
        except Exception as exc:  # a probe never passes on an unreadable reader
            print(f"[unclosed_trailer] unreadable: {exc}", file=sys.stderr)
            return 1
        print(f"[unclosed_trailer] {args.assert_closed} closed={ok}")
        return 0 if ok else 1
    if args.cmd == "reconcile":
        return 1 if reconcile(args.day, git or Git(), reader or make_reader()) else 0
    parser.print_usage()
    return 2


if __name__ == "__main__":
    sys.exit(main())
