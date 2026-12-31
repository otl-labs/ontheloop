"""What the shipped scope boundary leaves out of its source, written out by hand (rec-7290)."""

from __future__ import annotations

from typing import Any


def without_our_parts(name: str, data: dict[str, Any]) -> dict[str, Any]:
    """The parsed contract without the parts that say something of this repository alone; any other contract as it is."""
    if name != "implement-scope-boundary.yaml":
        return data
    content = {key: value for key, value in data["invariants"]["content"].items() if key != "earned_autonomy"}
    content["enforcement_coverage"] = [
        {**row, "residual_owner": "the upstream repository"} if "residual_owner" in row else row
        for row in content["enforcement_coverage"]
    ]
    rows = {key: value for key, value in data["sanction_rows"].items() if key != "roadmap_liveness_baseline_shrink"}
    invariants = {**data["invariants"], "content": content}
    return {**data, "invariants": invariants, "sanction_rows": rows, "unmodelled_companions": []}
