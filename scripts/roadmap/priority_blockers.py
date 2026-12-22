"""Read-only list of the open recs standing between now and a priority rec (rec-6242; interim, successor rec-5713).

``priority_blockers rec-N [...]`` walks dependencies from each named rec; ``--paused`` lists every open paused rec.
An unreadable reader prints UNAVAILABLE and exits 1, never an empty list (Decision 215).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from typing import Any, Optional

from scripts.ops_portal.rec_pause import BATCH, PAUSED_TAG, parse
from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader

_PAGE = 100


def _fetch(reader: Any, ids: list[str]) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for start in range(0, len(ids), BATCH):
        found, _missing = fetch_recs_by_ids(reader, ids[start : start + BATCH])
        rows.update({r["id"]: r for r in found})
    return rows


def _age_days(stamp: Any, today: date) -> Optional[int]:
    try:
        return (today - datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(timezone.utc).date()).days
    except ValueError:
        return None


def _describe(rec_id: str, row: Optional[dict], today: date) -> dict:
    if row is None:
        return {"id": rec_id, "state": "MISSING"}
    status = row.get("status")
    pause = parse(row)
    return {
        "id": rec_id,
        "state": "open" if status == "open" else "UNSATISFIED",
        "status": status,
        "priority": row.get("priority"),
        "title": row.get("title"),
        "pause": None
        if pause is None
        else {
            "reason": pause.reason,
            "review_by": pause.review_by.isoformat() if pause.review_by else None,
            "due": pause.due(today),
            "raised": pause.raised,
            "malformed": pause.malformed,
        },
        "owner": [t for t in row.get("tags") or [] if t.startswith("ws-")],
        "filed_days": _age_days(row.get("created_timestamp"), today),
        "touched_days": _age_days(row.get("last_updated_timestamp"), today),
    }


def walk(reader: Any, roots: list[str], today: date) -> dict:
    """One recs_by_ids call per 50 ids per level. Only a closed rec satisfies an edge; only an open one is walked."""
    rows = _fetch(reader, roots)
    blockers: dict[str, dict] = {}
    expanded = set(roots)
    level = [(root, [root]) for root in roots if root in rows]
    while level:
        edges = [(dep, path) for rec_id, path in level for dep in rows[rec_id].get("dependencies") or [] if dep not in path]
        rows.update(_fetch(reader, list(dict.fromkeys(d for d, _ in edges if d not in rows))))
        level = []
        for dep, path in edges:
            row = rows.get(dep)
            if dep in blockers or (row is not None and row.get("status") == "closed"):
                continue
            blockers[dep] = {**_describe(dep, row, today), "path": [*path, dep]}
            if row is not None and row.get("status") == "open" and dep not in expanded:
                expanded.add(dep)
                level.append((dep, [*path, dep]))
    return {"named": roots, "missing": [r for r in roots if r not in rows], "blockers": list(blockers.values())}


def paused(reader: Any, today: date) -> dict:
    """Every open paused rec: one recs_by_tag page per 100, then their reasons by recs_by_ids."""
    hits: list[dict] = []
    before = ""
    while True:
        page = reader.named(
            "recs_by_tag",
            tag=PAUSED_TAG,
            status="",
            since_ts="",
            priority="",
            source="",
            before=before,
            max_rows=str(_PAGE),
        )
        hits.extend(page)
        if not page or len(page) >= page[0]["total"]:
            break
        before = f"{page[-1]['last_updated_timestamp']}|{page[-1]['id']}"
    ids = [h["id"] for h in hits]
    rows = _fetch(reader, ids)
    unread = [i for i in ids if i not in rows]
    if unread:
        raise RuntimeError(f"recs_by_ids did not return {', '.join(unread)}")
    entries = [_describe(i, rows[i], today) for i in ids]
    entries = [e for e in entries if e["pause"] is not None]
    listed = [e for e in entries if not (e["pause"]["due"] and e["pause"]["raised"])]
    listed.sort(key=lambda e: (not e["pause"]["due"], e["pause"]["review_by"] or "", e["id"]))
    return {"paused": listed, "due_already_raised": len(entries) - len(listed)}


def _pause_text(pause: Optional[dict]) -> str:
    if pause is None:
        return "not paused"
    if pause["malformed"]:
        return "paused: MALFORMED (no single review date; pause or resume it)"
    marks = ["due" if pause["due"] else "not due", *(["raised"] if pause["raised"] else [])]
    return f"paused: {pause['reason'] or '(no reason line)'}; review {pause['review_by']} ({', '.join(marks)})"


def _days(value: Optional[int]) -> str:
    return "?" if value is None else f"{value}d"


def _render(entry: dict) -> str:
    path = f"\n    path: {' -> '.join(entry['path'])}" if "path" in entry else ""
    if entry["state"] == "MISSING":
        return f"{entry['id']} MISSING (the reader does not return it){path}"
    state = "" if entry["state"] == "open" else f" UNSATISFIED ({entry['status']})"
    return (
        f"{entry['id']} [{entry['priority']}]{state} {entry['title']}{path}\n"
        f"    {_pause_text(entry['pause'])}\n"
        f"    {', '.join(entry['owner']) or 'NO OWNER'}; filed {_days(entry['filed_days'])} ago, "
        f"touched {_days(entry['touched_days'])} ago"
    )


def _print(record: dict) -> None:
    if "blockers" in record:
        print(f"Open blockers of {', '.join(record['named'])}: {len(record['blockers'])}")
        for rec_id in record["missing"]:
            print(f"{rec_id} MISSING (named; the reader does not return it)")
        for entry in record["blockers"]:
            print(_render(entry))
    if "paused" in record:
        print(f"Open paused recs listed: {len(record['paused'])}")
        for entry in record["paused"]:
            print(_render(entry))
        print(f"{record['due_already_raised']} due pause(s) already raised")


def main(argv: Optional[list[str]] = None, *, reader: Any = None, today: Optional[date] = None) -> int:
    parser = argparse.ArgumentParser(prog="priority_blockers", description=__doc__.splitlines()[0])
    parser.add_argument("ids", nargs="*", metavar="rec-N", help="Priority recs to walk")
    parser.add_argument("--paused", action="store_true", help="List every open paused rec")
    parser.add_argument("--json", action="store_true", help="Print the record as JSON")
    args = parser.parse_args(argv)
    if not args.ids and not args.paused:
        parser.error("name at least one rec id, or pass --paused")
    bad = [i for i in args.ids if not re.fullmatch(r"rec-\d+", i)]
    if bad:
        parser.error(f"not a rec id: {', '.join(bad)}")
    today = today or datetime.now(timezone.utc).date()
    record: dict = {}
    try:
        reader = reader or make_reader()
        if args.ids:
            record.update(walk(reader, list(dict.fromkeys(args.ids)), today))
        if args.paused:
            record.update(paused(reader, today))
    except Exception as exc:
        message = f"UNAVAILABLE: {exc}"
        print(json.dumps({"error": message}) if args.json else message)
        return 1
    if args.json:
        print(json.dumps(record))
    else:
        _print(record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
