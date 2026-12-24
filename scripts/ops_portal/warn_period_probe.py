"""Read-only probe behind the warn-period audit rec's acceptance: exit 0 clear, 1 not clear, 2 UNMEASURABLE."""

from __future__ import annotations

from typing import Any, Optional

from scripts.ops_portal.ci_rca_runtime import classify_ci_rca_row
from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader


def assert_conformant(parent_id: str, since: str, profile: Optional[str], rows: Optional[list[dict[str, Any]]] = None) -> int:
    try:
        if rows is None:
            rows, _ = fetch_recs_by_ids(make_reader(profile=profile), [parent_id])
        row = next((r for r in rows if r.get("id") == parent_id), None)
        if row is None or row.get("source") != "ci_rca" or (row.get("created_timestamp") or "") < since:
            print(f"{parent_id}: UNMEASURABLE (no source=ci_rca parent in range)")
            return 2
        bucket, _checks = classify_ci_rca_row(row)
    except Exception as exc:  # noqa: BLE001
        print(f"{parent_id}: UNMEASURABLE ({type(exc).__name__})")
        return 2
    verdict = "not-conformant" if bucket == "non_conformant" else "clear"
    print(f"{parent_id}: {verdict}")
    return 1 if bucket == "non_conformant" else 0
