"""The one definition of a pause on a recommendation and the three moves on it (rec-6242).

A pause is the tag ``paused``, one tag ``pause-review-YYYY-MM-DD``, an optional tag ``pause-raised`` and one context
line ``PAUSED <set date>, review <review date>: <reason>``. Interim; the successor is rec-5713, which also owns the
write-time check of this shape.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader

PAUSED_TAG = "paused"
REVIEW_PREFIX = "pause-review-"
RAISED_TAG = "pause-raised"
MAX_DAYS = 90
BATCH = 50

_LINE_PREFIX = "PAUSED "
_OWN_LINE_RE = re.compile(r"PAUSED \d{4}-\d{2}-\d{2}, review ")
_LINE_RE = re.compile(r"^PAUSED (\d{4}-\d{2}-\d{2}), review \d{4}-\d{2}-\d{2}: (.*)$", re.MULTILINE)
_ID_RE = re.compile(r"rec-\d+")


class PauseRefused(ValueError):
    """A move refused before any write."""


@dataclass(frozen=True)
class Pause:
    review_by: Optional[date]
    set_on: Optional[str]
    reason: str
    raised: bool

    @property
    def malformed(self) -> bool:
        return self.review_by is None

    def due(self, today: date) -> bool:
        return self.review_by is not None and self.review_by <= today


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _as_date(text: str) -> Optional[date]:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _is_pause_tag(tag: str) -> bool:
    return tag in (PAUSED_TAG, RAISED_TAG) or tag.startswith(REVIEW_PREFIX)


def parse(row: dict) -> Optional[Pause]:
    """The pause of a rec row: None when not paused; malformed when the row has no single readable review date."""
    tags = row.get("tags") or []
    if PAUSED_TAG not in tags:
        return None
    dates = [t[len(REVIEW_PREFIX) :] for t in dict.fromkeys(tags) if t.startswith(REVIEW_PREFIX)]
    lines = _LINE_RE.findall(row.get("context") or "")
    set_on, reason = lines[-1] if lines else (None, "")
    return Pause(_as_date(dates[0]) if len(dates) == 1 else None, set_on, reason, RAISED_TAG in tags)


def _tags_without_pause(row: dict) -> list[str]:
    return [t for t in row.get("tags") or [] if not _is_pause_tag(t)]


def _context_without_pause(row: dict) -> str:
    lines = (row.get("context") or "").split("\n")
    return "\n".join(line for line in lines if not _OWN_LINE_RE.match(line)).rstrip()


def read_rows(reader: Any, ids: list[str]) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for start in range(0, len(ids), BATCH):
        found, _missing = fetch_recs_by_ids(reader, ids[start : start + BATCH])
        rows.update({r["id"]: r for r in found})
    return rows


def _checked_rows(ids: list[str], reader: Any, refusal: Callable[[dict], Optional[str]]) -> dict[str, dict]:
    """Every id's row, or PauseRefused naming every id that would be refused -- before any write."""
    wanted = list(dict.fromkeys(i.strip() for i in ids if i.strip()))
    if not wanted:
        raise PauseRefused("no rec id given")
    malformed = [i for i in wanted if not _ID_RE.fullmatch(i)]
    if malformed:
        raise PauseRefused(f"not a rec id: {', '.join(malformed)}")
    rows = read_rows(reader, wanted)
    problems = []
    for rec_id in wanted:
        why = "the reader does not return it" if rec_id not in rows else refusal(rows[rec_id])
        if why:
            problems.append(f"{rec_id} {why}")
    if problems:
        raise PauseRefused("; ".join(problems))
    return {i: rows[i] for i in wanted}


def _apply(
    verb: str,
    changes: dict[str, dict],
    update_rec: Callable[..., Any],
    reader: Any,
    profile: Optional[str],
) -> int:
    written: list[str] = []
    for rec_id, updates in changes.items():
        landed = False
        try:
            update_rec(rec_id, updates, profile=profile)
            landed = True
            row = read_rows(reader, [rec_id]).get(rec_id) or {}
            differs = [k for k, v in updates.items() if row.get(k) != v]
            if differs:
                raise RuntimeError(f"read-back differs in {', '.join(differs)}")
        except Exception as exc:
            rest = [i for i in changes if i not in written and not (landed and i == rec_id)]
            if landed:
                print(f"ERROR: {rec_id} was written but not verified", file=sys.stderr)
            print(f"ERROR: {verb} {rec_id} failed: {exc}", file=sys.stderr)
            print(f"ERROR: written: {', '.join(written) or 'none'}; not written: {', '.join(rest) or 'none'}", file=sys.stderr)
            return 1
        written.append(rec_id)
        print(f"{rec_id}: {verb}")
    return 0


def _refused(exc: Exception) -> int:
    print(f"ERROR: {exc}; nothing written", file=sys.stderr)
    return 1


def pause(
    ids: list[str],
    review_by: str,
    reason: str,
    *,
    update_rec: Callable[..., Any],
    reader: Any = None,
    today: Optional[date] = None,
    profile: Optional[str] = None,
) -> int:
    """Pause every id until *review_by*; on a paused rec this replaces the date and reason and clears raised."""
    today = today or _today()
    try:
        review = _as_date(review_by)
        if review is None:
            raise PauseRefused(f"review date {review_by!r} is not an ISO date (YYYY-MM-DD)")
        if not today < review <= today + timedelta(days=MAX_DAYS):
            raise PauseRefused(f"review date {review} must be after {today} and at most {MAX_DAYS} days out")
        reason = reason.strip()
        if not reason or len(reason.splitlines()) > 1:
            raise PauseRefused("the reason must be one non-empty line")
        reader = reader or make_reader(profile=profile)
        rows = _checked_rows(ids, reader, lambda r: None if r.get("status") == "open" else "is not open")
    except Exception as exc:
        return _refused(exc)
    line = f"{_LINE_PREFIX}{today.isoformat()}, review {review.isoformat()}: {reason}"
    changes = {
        rec_id: {
            "tags": [*_tags_without_pause(row), PAUSED_TAG, f"{REVIEW_PREFIX}{review.isoformat()}"],
            "context": f"{_context_without_pause(row)}\n{line}",
        }
        for rec_id, row in rows.items()
    }
    return _apply(f"paused until {review.isoformat()}", changes, update_rec, reader, profile)


def resume(ids: list[str], *, update_rec: Callable[..., Any], reader: Any = None, profile: Optional[str] = None) -> int:
    """Remove the pause tags and line from every id; a rec that is not paused is refused."""
    try:
        reader = reader or make_reader(profile=profile)
        rows = _checked_rows(
            ids, reader, lambda r: None if any(_is_pause_tag(t) for t in r.get("tags") or []) else "is not paused"
        )
    except Exception as exc:
        return _refused(exc)
    changes = {
        rec_id: {"tags": _tags_without_pause(row), "context": _context_without_pause(row)} for rec_id, row in rows.items()
    }
    return _apply("resumed", changes, update_rec, reader, profile)


def raise_(
    ids: list[str],
    *,
    update_rec: Callable[..., Any],
    reader: Any = None,
    today: Optional[date] = None,
    profile: Optional[str] = None,
) -> int:
    """Mark a due pause as put to the operator."""
    today = today or _today()

    def refusal(row: dict) -> Optional[str]:
        found = parse(row)
        if found is None:
            return "is not paused"
        if found.malformed:
            return "has a malformed pause (pause or resume it)"
        return None if found.due(today) else f"is not due until {found.review_by}"

    try:
        reader = reader or make_reader(profile=profile)
        rows = _checked_rows(ids, reader, refusal)
    except Exception as exc:
        return _refused(exc)
    changes = {rec_id: {"tags": [*(t for t in row["tags"] if t != RAISED_TAG), RAISED_TAG]} for rec_id, row in rows.items()}
    return _apply("marked raised", changes, update_rec, reader, profile)


def add_arguments(parser: argparse.ArgumentParser, action: argparse._MutuallyExclusiveGroup) -> None:
    action.add_argument("--pause-rec", metavar="IDS", help="Pause open recs (comma-joined ids) until a review date")
    action.add_argument("--resume-rec", metavar="IDS", help="Remove the pause from recs (comma-joined ids)")
    action.add_argument("--raise-pause", metavar="IDS", help="Mark due pauses as put to the operator (comma-joined ids)")
    group = parser.add_argument_group("--pause-rec fields")
    group.add_argument("--review-by", metavar="YYYY-MM-DD", help=f"Review date, at most {MAX_DAYS} days out")
    group.add_argument("--pause-reason", metavar="TEXT", help="One line saying why the recs are paused")


def dispatch(args: argparse.Namespace, update_rec: Callable[..., Any], record_dests: Iterable[str]) -> Optional[int]:
    """Run the pause action in *args* and return its exit code; None when *args* names no pause action."""
    fields = {"--review-by": args.review_by, "--pause-reason": args.pause_reason}
    if any(v is not None for v in (args.pause_rec, args.resume_rec, args.raise_pause)):
        given = sorted(d for d in record_dests if getattr(args, d, None) is not None)
        if given:
            print(f"ERROR: a pause action takes no record field ({', '.join(given)}); nothing written", file=sys.stderr)
            return 1
    if args.pause_rec is None:
        stray = [flag for flag, value in fields.items() if value is not None]
        if stray:
            print(f"ERROR: {', '.join(stray)} only goes with --pause-rec; nothing written", file=sys.stderr)
            return 1
    else:
        missing = [flag for flag, value in fields.items() if value is None]
        if missing:
            print(f"ERROR: --pause-rec requires {', '.join(missing)}; nothing written", file=sys.stderr)
            return 1
        return pause(args.pause_rec.split(","), args.review_by, args.pause_reason, update_rec=update_rec, profile=args.profile)
    if args.resume_rec is not None:
        return resume(args.resume_rec.split(","), update_rec=update_rec, profile=args.profile)
    if args.raise_pause is not None:
        return raise_(args.raise_pause.split(","), update_rec=update_rec, profile=args.profile)
    return None
