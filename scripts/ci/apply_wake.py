#!/usr/bin/env python3
"""Best-effort post-merge SHA->PR wake for terraform-apply-sandbox.yml (CD.35 5.3 / Decision 76).

Stdlib-only: the apply jobs install no Python dependencies. Extracted from the two inline wake step
bodies so the workflow stays under its structural-size budget (Decision 128/166). Every gh error or
unresolved PR prints a line and exits 0 -- the wake is best-effort and nothing depends on it.

Caller: terraform-apply-sandbox.yml (gated-apply), the one job that applies.

Environment: REPO, SHA (commit whose PR is resolved), HEAD_SHA (github.sha) and APPLY_OUTCOME.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Optional

_ACK_RETRY = (
    "After review, start terraform-apply-sandbox.yml on main with acknowledge_red_commit set to the red commit; that run "
    "plans main again and asks for the one approval."
)
_JOBS = ("gated-apply",)


def render_message(job: str, apply_outcome: str, sha: str, head_sha: str) -> str:
    if apply_outcome == "refused":
        return (
            f"gated-apply applied {head_sha} after the operator's approval but the drift guard REFUSED the green convergence "
            "write: a drift red arrived after the precondition (or the guard read failed), so the record was NOT "
            f"overwritten. Review the drift. {_ACK_RETRY} (Best-effort wake.)"
        )
    if apply_outcome == "success":
        return (
            f"gated-apply converged GREEN for {head_sha} (applied in CD after the operator's approval); convergence record "
            "updated with commit_sha and plan_sha. (Best-effort wake; next planning session re-checks the record.)"
        )
    return (
        f"gated-apply did NOT converge (RED) for {head_sha}; ci-rca will file a source=ci_rca rec. "
        f"{_ACK_RETRY} (Best-effort wake.)"
    )


def _resolve_pr(repo: str, sha: str) -> Optional[str]:
    try:
        result = subprocess.run(
            ["gh", "api", f"repos/{repo}/commits/{sha}/pulls", "--jq", ".[0].number"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    number = result.stdout.strip() if result.returncode == 0 else ""
    return number if number and number != "null" else None


def main(argv: Optional[list[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "--job" or argv[1] not in _JOBS:
        print("usage: python3 -m scripts.ci.apply_wake --job gated-apply", file=sys.stderr)
        return 2
    env = os.environ.get
    repo, sha = env("REPO", ""), env("SHA", "")
    pr_number = _resolve_pr(repo, sha)
    if pr_number is None:
        print(f"No originating PR resolved for {sha}; next-planning-session baseline applies.")
        return 0
    message = render_message(argv[1], env("APPLY_OUTCOME", ""), sha, env("HEAD_SHA", ""))
    try:
        subprocess.run(
            ["gh", "pr", "comment", pr_number, "--repo", repo, "--body", message],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        print(f"wake comment not posted: {exc}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
