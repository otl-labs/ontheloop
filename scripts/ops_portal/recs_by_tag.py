"""Every rec that carries a tag, past the 100-row page of the reader's recs_by_tag verb."""

from __future__ import annotations

from typing import Any

PAGE = 100


def _read_pages(reader: Any, tag: str, status: str) -> tuple[list[dict[str, Any]], int]:
    """(the rows read, the count the first page announced).

    The verb's total counts every matching row past the cursor, before the cap (src/common/ducklake_named_reads.py), so a page
    as long as its own total is the last one.
    """
    rows: dict[str, dict[str, Any]] = {}
    announced = 0
    before = ""
    while True:
        page = reader.named(
            "recs_by_tag",
            tag=tag,
            status=status,
            since_ts="",
            priority="",
            source="",
            before=before,
            max_rows=str(PAGE),
        )
        new = {r["id"]: r for r in page if r["id"] not in rows}
        announced = announced or (page[0]["total"] if page else 0)
        rows.update(new)
        if not new or len(page) >= page[0]["total"]:
            return list(rows.values()), announced
        before = f"{page[-1]['last_updated_timestamp']}|{page[-1]['id']}"


def recs_by_tag(reader: Any, tag: str, status: str) -> list[dict[str, Any]]:
    """All rows of the tag in these statuses; raises when two reads both return fewer than the reader announced.

    A rec updated between two page reads moves ahead of the cursor and is missed, so a short read is repeated once.
    """
    for _ in range(2):
        rows, announced = _read_pages(reader, tag, status)
        if len(rows) >= announced:
            return rows
    raise RuntimeError(f"recs_by_tag {tag}: {announced} recs announced, only {len(rows)} returned")
