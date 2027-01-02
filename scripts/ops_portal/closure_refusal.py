"""What the trailer-closure job reports when a Decision 186 closure refusal leaves a rec open (rec-4088).

The refusal itself stays loud-not-red (Decision 186 pt 7): the job exits 0. This module adds the three things a
refusal needs to be acted on without a hunt: a GitHub warning annotation, the fix sha stamped on the open ci_rca
rec, and, only when the rec's acceptance verdict holds, the exact sanctioned hand-close command
(docs/contracts/ci-rca-lifecycle.yaml closure_dependency.manual_route). Nothing here closes a rec.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Callable, Optional

from scripts.ops_portal import closure_gate
from scripts.ops_portal.closing_record_gate import holds_record_for

ESCAPE_CLOSURE_REFUSAL_MARKER = "[REC-AUTOCLOSE] Decision 186 closure refusal"
# The run id is the segment after /actions/runs/; a job, an attempt, a query or a fragment may follow it.
_WORKFLOW_RUN_URL = re.compile(r"https?://[^?#]*/actions/runs/([0-9]+)(?=[/?#]|$)")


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
    run_url: str = "",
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
    if holds_record_for(verdict, rec_id, row.get("acceptance")):
        print(
            f"rec-autoclose: next step for {rec_id}: "
            + _hand_close_command(
                rec_id, fix_sha, "Decision 186 artifact stamped by hand after trailer refusal", True, True, run_url
            )
        )
    else:
        shown = (verdict or {}).get("verdict") or "absent"
        print(
            f"rec-autoclose: no hand close for {rec_id}: acceptance verdict is {shown}; follow git-ops.yaml resolves_trailer"
        )


def _basis_flags(run_url: str) -> str:
    """The closure basis (rec-3096): the run id when run_url is a workflow run's http(s) URL, else an approval ref."""
    run = _WORKFLOW_RUN_URL.match(run_url)
    if run:
        return f"--closure-verdict satisfied --verdict-run {run.group(1)}"
    return "--closure-verdict satisfied --closure-approval-ref <operator approval ref>"


def _hand_close_command(
    rec_id: str, fix_sha: str, why: str, with_fix_sha: bool, with_artifact: bool, run_url: str = ""
) -> str:
    cmd = (
        f"bin/venv-python -m scripts.ops_data_portal --update-rec {rec_id} --status closed "
        f'--resolution "Fixed by {fix_sha}; {why}"'
    )
    if with_artifact:
        waivers = " | ".join(sorted(closure_gate.WAIVER_CATEGORIES))
        cmd += " --closure-artifact <kind:ref the fix added or changed>"
        if with_fix_sha:
            cmd += f" --closure-fix-sha {fix_sha}"
        cmd += f" {_basis_flags(run_url)}"
        cmd += f' (or --closure-waiver-category <{waivers}> --closure-waiver-reason "<proof>")'
    else:
        if with_fix_sha:
            cmd += f" --closure-fix-sha {fix_sha}"
        cmd += f" {_basis_flags(run_url)}"
    return cmd


def report_transport_error(
    rec_id: str,
    exc: Exception,
    fix_sha: str,
    verdict: Optional[dict],
    existing: Optional[dict],
    run_url: str,
    closing_sha: str,
) -> None:
    """The job's non-gate (writer or reader) error: print the verdict and the verdict-bound next step (rec-4770)."""
    shown = (verdict or {}).get("verdict") or "absent"
    print(f"rec-autoclose: ERROR closing {rec_id}: {exc} (acceptance verdict: {shown})", file=sys.stderr)
    row = existing or {}
    range_bound = closing_sha != os.environ.get("GITHUB_SHA", closing_sha)
    holds = holds_record_for(verdict, rec_id, row.get("acceptance"))
    if holds and not range_bound:
        ctx_raw = row.get("context_v2_json")
        stampable = closure_gate.closure_stamps_applicable(ctx_raw)
        escape = stampable and closure_gate.is_escape_classified(closure_gate.parse_context_json(ctx_raw))
        why = "closed by hand after the trailer job's writer error"
        print(
            f"rec-autoclose: next step for {rec_id}: " + _hand_close_command(rec_id, fix_sha, why, stampable, escape, run_url)
        )
        if not stampable and row.get("source") == "ci_rca":
            print(
                f'rec-autoclose: then stamp {rec_id}: bin/venv-python -c "from scripts.ops_portal.ci_rca_lifecycle '
                f"import stamp_fixed_by_sha; stamp_fixed_by_sha('{rec_id}', '{fix_sha}')\""
            )
        return
    if range_bound:
        reason = f"TRAILER-RANGE: closing sha {closing_sha} is not this run's head"
    else:
        reason = f"acceptance verdict {shown} does not resolve for this rec's current acceptance"
    tail = f"re-run {run_url}" if run_url.startswith("https://") else "re-run the recover command"
    print(f"rec-autoclose: no hand close for {rec_id}: {reason}; {tail} so the gate decides again")
# timing trial, never merged
