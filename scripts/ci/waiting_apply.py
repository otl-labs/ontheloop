"""Print the URL of a terraform-apply-sandbox run on main that has not finished, or nothing.

terraform-drift.yml pipes the workflow's run listing here before it records a merged but unapplied change. Any doubt
(an empty or malformed listing) prints nothing, so the change is recorded and ages as before. The caller lists
unfiltered, because GitHub serves filtered run listings from an index that can lag (rec-5909).
"""

from __future__ import annotations

import json
import sys

UNFINISHED = frozenset({"waiting", "pending", "queued", "in_progress", "requested"})


def unfinished_run_url(listing: str) -> str:
    """The oldest unfinished push or dispatch run's URL, else ""."""
    try:
        runs = json.loads(listing)["workflow_runs"]
        live = [
            run
            for run in runs
            if run["event"] in ("push", "workflow_dispatch") and run["head_branch"] == "main" and run["status"] in UNFINISHED
        ]
        return str(live[-1]["html_url"]) if live else ""
    except (ValueError, KeyError, TypeError):
        return ""


if __name__ == "__main__":  # pragma: no cover
    print(unfinished_run_url(sys.stdin.read()))
