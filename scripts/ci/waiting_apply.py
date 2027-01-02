"""Print the URL of a terraform-apply-sandbox run on main that has not finished, or nothing.

newer_applied_run_url is the apply run's own order check: a run that finds a newer run already applied stops before it
plans or applies, because its tree is older than what is live. There any doubt refuses.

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


def newer_applied_run_url(runs: list[dict[str, object]], run_id: int) -> str:
    """The URL of a push or dispatch run on main that is newer than run_id and ended in success, else ""; bad rows raise."""
    newer = [
        run
        for run in runs
        if run["event"] in ("push", "workflow_dispatch")
        and run["head_branch"] == "main"
        and run["conclusion"] == "success"
        and int(str(run["id"])) > run_id
    ]
    return str(newer[-1]["html_url"]) if newer else ""


if __name__ == "__main__":  # pragma: no cover
    print(unfinished_run_url(sys.stdin.read()))
