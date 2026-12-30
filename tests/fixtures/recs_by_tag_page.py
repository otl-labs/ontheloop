"""One page of the reader's recs_by_tag verb over in-memory rows, for the fakes of its callers."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

_ROW_CAP = 100


def _key(stamp: str, rec_id: str) -> tuple[datetime, str]:
    return datetime.fromisoformat(stamp), rec_id


def recs_by_tag_page(rows: Iterable[dict[str, Any]], params: dict[str, Any], *, cap: int = _ROW_CAP) -> list[dict[str, Any]]:
    """Newest first, rows strictly past the cursor, at most cap; total counts every row past the cursor, before the cap.

    The verb's description in src/common/ducklake_named_reads.py is the contract, and tests/test_ducklake_named_reads.py runs
    its SQL. A bound this fake does not model must be empty.
    """
    assert params["since_ts"] == params["priority"] == params["source"] == ""
    statuses = (params["status"] or "open").split(",")
    hits = [r for r in rows if params["tag"] in (r.get("tags") or []) and (statuses == ["all"] or r["status"] in statuses)]
    hits.sort(key=lambda r: _key(r["last_updated_timestamp"], r["id"]), reverse=True)
    if params["before"]:
        cursor = _key(*params["before"].split("|"))
        hits = [r for r in hits if _key(r["last_updated_timestamp"], r["id"]) < cursor]
    page = hits[: min(int(params["max_rows"]), cap)]
    return [{k: v for k, v in r.items() if k != "context"} | {"total": len(hits)} for r in page]
