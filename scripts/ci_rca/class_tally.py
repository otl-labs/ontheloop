"""Failure-class tally: one prevention rec when a failing check comes back (rec-4441).

A red "returns" when its class key has at least threshold - 1 earlier reds inside window_days that were closed
when it was filed, with no red of that key still open then. Each return is recorded on one class rec per key:
filed High, raised to Critical by a further return while it stays open. Every pass recomputes from the stored
reds, so a second run changes nothing and a missed run repairs itself. No model is involved.

A class rec is never source=ci_rca (red_overlap reads every open row of that source as a red), and nothing
here closes a rec.

CLI: no arguments tallies; --reconcile --since TS --until TS proves a window and exits 0, 1 (a return nothing
records, or two open class recs for one key) or 2 (no red in the window).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Optional

import yaml

from scripts.paths import contract
from src.common.ducklake_reader_client import fetch_recs_by_ids
from src.common.ducklake_scd2_schema import STATUS_TRANSITIONS

CLASS_TAG = "ci-rca-recurring-class"
LATE_DAYS = 7
_PAGE = 100
_IDS_PER_READ = 50
_ACTIVE = STATUS_TRANSITIONS["ops_recommendations"]["active"]
_RESOLVED = STATUS_TRANSITIONS["ops_recommendations"]["resolved"]
_NEW_TEST_FILE = "tests/test_ci_rca_class_prevention.py"

History = Callable[[str], list[dict]]


def class_tag(key: str) -> str:
    return "ci-rca-class-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _ts(raw: Any) -> datetime:
    parsed = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _ctx(row: dict) -> dict:
    raw = row.get("context_v2_json")
    if not raw:
        return {}
    loaded = json.loads(raw) if isinstance(raw, str) else raw
    return dict(loaded) if isinstance(loaded, dict) else {}


def _key_of(row: dict) -> Optional[str]:
    key = _ctx(row).get("class_key")
    return key if isinstance(key, str) and key else None


def load_parameters() -> tuple[int, int]:
    """(window_days, threshold) from red-main-recovery.yaml; a missing or non-positive value raises."""
    doc = yaml.safe_load(contract("red-main-recovery.yaml").read_text(encoding="utf-8"))
    preventive = doc["recovery_policy"]["preventive"]
    values = preventive["window_days"], preventive["threshold"]
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in values) or values[1] < 2:
        raise ValueError(f"recovery_policy.preventive needs window_days >= 1 and threshold >= 2; got {values}")
    return values


def read_reds(reader: Any) -> list[dict]:
    """Every source=ci_rca row, open or closed; above the reader's response cap this raises."""
    return list(reader.current_state("ops_recommendations", row_filter="source = 'ci_rca'"))


def read_class_recs(reader: Any, tag: str) -> list[dict]:
    """Every class rec carrying *tag*, read by id because recs_by_tag returns no context."""
    hits = reader.named(
        "recs_by_tag", tag=tag, status="all", since_ts="", priority="", source="", before="", max_rows=str(_PAGE)
    )
    if len(hits) >= _PAGE:
        raise RuntimeError(f"recs_by_tag {tag}: a full page of {_PAGE} rows; the answer may be short")
    ids = [h["id"] for h in hits]
    rows: list[dict] = []
    for start in range(0, len(ids), _IDS_PER_READ):
        found, missing = fetch_recs_by_ids(reader, ids[start : start + _IDS_PER_READ])
        if missing:
            raise RuntimeError(f"recs_by_ids did not return {', '.join(missing)}")
        rows.extend(found)
    return rows


def _members(class_rec: dict) -> list[str]:
    return list(_ctx(class_rec).get("member_reds") or [])


def _status_at(history: list[dict], moment: datetime, rec_id: str) -> str:
    """The status of the version in force at *moment*, chosen by timestamp and never by list position."""
    before = [v for v in history if _ts(v["last_updated_timestamp"]) <= moment]
    if not before:
        raise RuntimeError(f"rec_history of {rec_id} holds no version at or before {moment.isoformat()}")
    return max(before, key=lambda v: (_ts(v["last_updated_timestamp"]), str(v.get("ulid") or "")))["status"]


def recurrences(
    reds: list[dict],
    named: Callable[[str, str], bool],
    history: History,
    window_days: int,
    threshold: int,
) -> Iterator[tuple[str, dict, list[dict]]]:
    """Yield (key, red, earlier closed reds in the window) for each return that *named* does not know.

    Lazy, so a write made for one return is visible to *named* before the next one is judged.
    """
    by_key: dict[str, list[dict]] = {}
    for red in sorted(reds, key=lambda r: (_ts(r["created_timestamp"]), str(r["id"]))):
        key = _key_of(red)
        if key:
            by_key.setdefault(key, []).append(red)
    seen: dict[str, list[dict]] = {}

    def versions(rec_id: str) -> list[dict]:
        if rec_id not in seen:
            seen[rec_id] = history(rec_id)
        return seen[rec_id]

    for key, group in by_key.items():
        for position, red in enumerate(group):
            filed = _ts(red["created_timestamp"])
            earlier = [r for r in group[:position] if _ts(r["created_timestamp"]) < filed]
            recent = [r for r in earlier if filed - _ts(r["created_timestamp"]) <= timedelta(days=window_days)]
            if len(recent) < threshold - 1 or named(key, red["id"]):
                continue
            states = {r["id"]: _status_at(versions(r["id"]), filed, r["id"]) for r in earlier}
            if any(state in _ACTIVE for state in states.values()):
                continue
            closed = [r for r in recent if states[r["id"]] in _RESOLVED]
            if len(closed) >= threshold - 1:
                yield key, red, closed


def _clamp(text: Any, limit: int) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def _member_line(red: dict) -> str:
    fix = _ctx(red).get("fixed_by_sha")
    return (
        f"{red['id']} (filed {_ts(red['created_timestamp']).date().isoformat()}, fix {str(fix)[:12] if fix else 'unrecorded'})"
    )


def _lead_lines(reds: list[dict]) -> list[str]:
    return [
        f"Lead from {r['id']}: {_clamp(_ctx(r)['preventive_action'], 300)}" for r in reds if _ctx(r).get("preventive_action")
    ]


def _escape_fields(red: dict) -> dict:
    """The red's escape fields, so Decision 186's closing gate binds the class rec too."""
    ctx = _ctx(red)
    out: dict = {}
    if ctx.get("escape_class"):
        out["escape_class"] = ctx["escape_class"]
    mode = (ctx.get("detection_gap") or {}).get("escape_mode")
    if mode:
        out["detection_gap"] = {"escape_mode": mode}
    return out


def _probe(key: str) -> tuple[str, str]:
    """(file, acceptance): a test node that does not exist yet, in the failing test file when the key is one."""
    path = key if key.startswith("tests/") and key.endswith(".py") else _NEW_TEST_FILE
    node = f"{path}::test_prevents_{class_tag(key).rsplit('-', 1)[1]}"
    return path, f"bin/venv-python -m pytest {shlex.quote(node)} -q"


def _new_rec(key: str, members: list[dict], window_days: int) -> tuple[dict, dict]:
    path, acceptance = _probe(key)
    context = " ".join(
        [
            f"The check '{key}' broke main again within {window_days} days of an earlier red of it being fixed.",
            "Prevent the class, not the single red.",
            "Member reds: " + "; ".join(_member_line(r) for r in members) + ".",
            *_lead_lines(members),
        ]
    )
    fields = {
        "title": _clamp(f"Prevent the repeating CI red in {key}", 200),
        "file": path,
        "status": "open",
        "source": "workflow-audit",
        "effort": "M",
        "priority": "High",
        "risk": "medium",
        "tags": [CLASS_TAG, class_tag(key)],
        "context": context,
        "acceptance": acceptance,
    }
    blob = {"class_key": key, "member_reds": [r["id"] for r in members], **_escape_fields(members[-1])}
    return fields, blob


def record(key: str, red: dict, earlier: list[dict], class_recs: list[dict], window_days: int) -> str:
    """File the key's class rec, or add the red to the open one and raise it to Critical."""
    from scripts.ops_data_portal import file_rec, update_rec  # noqa: PLC0415

    open_recs = sorted((r for r in class_recs if r.get("status") in _ACTIVE), key=lambda r: str(r["id"]))
    if not open_recs:
        fields, blob = _new_rec(key, [*earlier, red], window_days)
        return file_rec(fields, context_v2_json=blob)
    target = open_recs[0]
    known = _members(target)
    added = [r for r in [*earlier, red] if r["id"] not in known]
    blob = {**_ctx(target), "member_reds": known + [r["id"] for r in added], **_escape_fields(red)}
    context = " ".join(
        [
            str(target.get("context") or ""),
            "Returned again: " + "; ".join(_member_line(r) for r in added) + ".",
            *_lead_lines(added),
        ]
    )
    update_rec(target["id"], {"priority": "Critical", "context": context, "context_v2_json": json.dumps(blob)})
    return target["id"]


def _history_of(reader: Any) -> History:
    return lambda rec_id: list(reader.named("rec_history", id=rec_id))


def tally(reader: Any, now: datetime) -> int:
    """Record every unrecorded return; 1 when one is first recorded more than LATE_DAYS after its red."""
    window_days, threshold = load_parameters()
    class_recs: dict[str, list[dict]] = {}

    def named(key: str, red_id: str) -> bool:
        class_recs[key] = read_class_recs(reader, class_tag(key))
        return any(red_id in _members(r) for r in class_recs[key])

    late = []
    for key, red, earlier in recurrences(read_reds(reader), named, _history_of(reader), window_days, threshold):
        rec_id = record(key, red, earlier, class_recs[key], window_days)
        print(f"class tally: {red['id']} returned in {key}; recorded on {rec_id}")
        if now - _ts(red["created_timestamp"]) > timedelta(days=LATE_DAYS):
            late.append(red["id"])
    if late:
        print(f"::error::class tally: recorded more than {LATE_DAYS} days late: {', '.join(late)}", file=sys.stderr)
        return 1
    return 0


def _unkeyed_reason(red: dict) -> str:
    ctx = _ctx(red)
    if not ctx.get("evidence_bundle_ref"):
        return "no_bundle"
    if ctx.get("workflow_tier") == "CI":
        return "ci_tier_no_failing_check_or_older_commit"
    return "other"


def reconcile(reader: Any, since: datetime, until: datetime) -> tuple[dict, int]:
    """Account for every red filed in [since, until): keyed or not, returned or not, recorded or not."""
    window_days, threshold = load_parameters()
    reds = read_reds(reader)
    inside = [r for r in reds if since <= _ts(r["created_timestamp"]) < until]
    class_recs = read_class_recs(reader, CLASS_TAG)
    recorded_ids = {red_id for rec in class_recs for red_id in _members(rec)}
    inside_ids = {r["id"] for r in inside}
    returned = [
        red["id"]
        for _, red, _ in recurrences(reds, lambda _k, _i: False, _history_of(reader), window_days, threshold)
        if red["id"] in inside_ids
    ]
    open_per_key: dict[str, list[str]] = {}
    for rec in class_recs:
        if rec.get("status") in _ACTIVE:
            open_per_key.setdefault(str(_ctx(rec).get("class_key")), []).append(rec["id"])
    report = {
        "reds": len(inside),
        "keyed": sum(1 for r in inside if _key_of(r)),
        "unkeyed": [{"id": r["id"], "reason": _unkeyed_reason(r)} for r in inside if not _key_of(r)],
        "returned": returned,
        "recorded": [i for i in returned if i in recorded_ids],
        "unaccounted": sum(1 for i in returned if i not in recorded_ids),
        "duplicate_open_class_recs": {k: v for k, v in open_per_key.items() if len(v) > 1},
    }
    if not inside:
        return report, 2
    return report, 1 if report["unaccounted"] or report["duplicate_open_class_recs"] else 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ci_rca failure-class tally (rec-4441)")
    parser.add_argument("--reconcile", action="store_true")
    parser.add_argument("--since")
    parser.add_argument("--until")
    args = parser.parse_args(argv)
    if args.reconcile and not (args.since and args.until):
        parser.error("--reconcile needs --since and --until")
    from src.common.ducklake_reader_client import make_reader  # noqa: PLC0415

    try:
        if args.reconcile:
            report, code = reconcile(make_reader(), _ts(args.since), _ts(args.until))
            print(json.dumps(report))
            return code
        return tally(make_reader(), datetime.now(timezone.utc))
    except Exception as exc:  # noqa: BLE001 -- any unreadable input or failed write reds the step
        print(f"::error::class tally failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
