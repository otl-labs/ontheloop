"""Premerge leg of the Decision 186 closure obligation (rec-4088): a merge-time preview of the gate that
scripts.ops_portal.update_rec enforces at close time, so a bundled escape-classified rec without a stamped
closure artifact is refused before the merge instead of left open by the trailer-closure job.

A preview, never a second gate on update_rec: the predicate is closure_gate.obligation_met, and the touched set
is the fix diff close_recs_from_trailer would bind (a proof merge binds to its build merge).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Optional

from scripts.checks.verification import proof_file
from scripts.ops_portal import closure_gate


def fix_touched(root: Path, base: str, head: str) -> Optional[set[str]]:
    """Files the fix diff touches, or None when git cannot say (None never resolves an artifact)."""
    result = subprocess.run(  # noqa: S603 -- literal argv, read-only git verb
        ["git", "diff", "--name-only", f"{base}..{head}"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        return None
    changed = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    head_sha = subprocess.run(  # noqa: S603 -- literal argv, read-only git verb
        ["git", "rev-parse", head], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    ).stdout.strip()
    fix = proof_file.fix_sha(head_sha or head, changed, root)
    if fix == (head_sha or head):
        return changed
    return closure_gate.changed_files(fix, root)


def premerge_closure_refusals(rows: list[dict[str, Any]], touched: Optional[set[str]], root: Path) -> list[str]:
    """One refusal block per live escape-classified row whose obligation does not hold against touched."""
    bound = closure_gate.bound_statuses()
    lines: list[str] = []
    for row in rows:
        if row.get("status") in bound:
            continue
        ctx = closure_gate.parse_context_json(row.get("context_v2_json"))
        if closure_gate.obligation_met(ctx, touched, root):
            continue
        rec = row.get("id")
        categories = " | ".join(sorted(closure_gate.WAIVER_CATEGORIES))
        lines.append(
            f"PREMERGE CLOSURE-ARTIFACT {rec} escape-classified: no stamped closure_artifact or waiver resolves "
            "against this merge's fix diff"
        )
        lines.append(
            f"  remedy: bin/venv-python -m scripts.ops_data_portal --update-rec {rec} "
            "--closure-artifact pytest:<node id this fix adds or changes>"
        )
        lines.append(f'  remedy: or --closure-waiver-category <{categories}> --closure-waiver-reason "<proof>"')
    return lines


def premerge_leg(rows: Optional[list[dict[str, Any]]], root: Path, base: str, head: str) -> bool:
    """Print the refusal lines for the expected recs' rows (None = reader failure, never a refusal); False refuses."""
    if rows is None:
        print("PREMERGE CLOSURE-ARTIFACT unavailable")
        return True
    lines = premerge_closure_refusals(rows, fix_touched(root, base, head), root)
    for line in lines:
        print(line)
    return not lines
