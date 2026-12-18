"""What the trailer-closure job reports when a Decision 186 closure refusal leaves a rec open (rec-4088).

The refusal itself stays loud-not-red (Decision 186 pt 7): the job exits 0. This module adds the three things a
refusal needs to be acted on without a hunt: a GitHub warning annotation, the fix sha stamped on the open ci_rca
rec, and, only when the rec's acceptance verdict holds, the exact sanctioned hand-close command
(docs/contracts/ci-rca-lifecycle.yaml closure_dependency.manual_route). Nothing here closes a rec.
"""

from __future__ import annotations

import os
from typing import Callable, Optional

from scripts.ops_portal import closure_gate

ESCAPE_CLOSURE_REFUSAL_MARKER = "[REC-AUTOCLOSE] Decision 186 closure refusal"


def mirror_refusal_to_step_summary(heading: str, marker: str) -> None:
    """Best-effort mirror to $GITHUB_STEP_SUMMARY (Decision 155 shape) -- never raises; a CI-only
    convenience, absent in a local run where the env var is unset. `heading` is parametrised
    (never hardcoded) so a caller's refusal shape is never mislabelled as another caller's."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as f:  # noqa: PTH123 -- mirrors decisions.py:183's precedent
        f.write(f"\n## {heading}\n\n{marker}\n")


def report_closure_refusal(
    rec_id: str,
    exc: Exception,
    fix_sha: str,
    verdict: Optional[dict],
    existing: Optional[dict],
    stamp: Callable[[str, str], None],
) -> None:
    marker = f"{ESCAPE_CLOSURE_REFUSAL_MARKER}: {rec_id} left OPEN -- {exc}"
    print(marker)
    mirror_refusal_to_step_summary(ESCAPE_CLOSURE_REFUSAL_MARKER, marker)
    print(f"::warning title=Decision 186 closure refusal::{rec_id} left OPEN after its fix {fix_sha} merged")
    row = existing or {}
    if row.get("source") == "ci_rca":
        try:
            stamp(rec_id, fix_sha)
        except Exception as stamp_exc:  # noqa: BLE001 -- best effort, never changes the exit code
            print(f"rec-autoclose: WARN could not stamp fixed_by_sha on {rec_id}: {stamp_exc}")
    if closure_gate.holds_record_for(verdict, rec_id, row.get("acceptance")):
        waivers = " | ".join(sorted(closure_gate.WAIVER_CATEGORIES))
        print(
            f"rec-autoclose: next step for {rec_id}: bin/venv-python -m scripts.ops_data_portal --update-rec {rec_id} "
            f'--status closed --resolution "Fixed by {fix_sha}; Decision 186 artifact stamped by hand after trailer '
            'refusal" --closure-artifact <kind:ref the fix added or changed> '
            f'--closure-fix-sha {fix_sha} (or --closure-waiver-category <{waivers}> --closure-waiver-reason "<proof>")'
        )
    else:
        shown = (verdict or {}).get("verdict") or "absent"
        print(
            f"rec-autoclose: no hand close for {rec_id}: acceptance verdict is {shown}; follow git-ops.yaml resolves_trailer"
        )
