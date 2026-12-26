"""Read DuckLake scans out of a DuckDB JSON profile on both engine lines (1.5.x nests from the root, 2.x under `operator`)."""

from __future__ import annotations

from typing import Any


def statement_text(profile: dict[str, Any]) -> str:
    """Return the profiled SQL text."""
    return str(profile["query_name"] if "query_name" in profile else profile["query"]["sql"])


def ducklake_scans(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Return each file-reading scan's extra_info, with `Table` reduced to its bare table name."""
    roots = profile["operator"] if "operator" in profile else [profile]
    found: list[dict[str, Any]] = []
    pending = list(roots)
    while pending:
        node = pending.pop()
        extra = node.get("extra_info") or {}
        if "Total Files Read" in extra:
            found.append({**extra, "Table": str(extra.get("Table", "")).rsplit(".", 1)[-1]})
        pending.extend(node.get("children") or [])
    return found
