"""Merge-leg refusal predicate for the Resolves: trailer closure gate (rec-3775 / rec-3901).

Pure predicate over an already-computed changed-file set: resolve a fact or return a verdict;
never write, file, retry, or downgrade a status (Decision 55/72). This module imports neither
`changed_files` nor `subprocess` -- CALLER OWNS THE I/O:
scripts.ops_portal.ci_rca_lifecycle.close_recs_from_trailer calls
scripts.ops_portal.closure_gate.changed_files(commit_sha, ROOT) and passes the result in here, so
this module stays trivially unit-testable and ships no dead import (ruff F401).
"""

from __future__ import annotations

import re

_PLAN_PREFIX = "docs/plans/"
PROOF_PATH_RE = re.compile(r"^docs/plans/proof/[a-z0-9][a-z0-9-]*[.]yaml$")


def merge_leg_refuses(changed: set[str] | None) -> bool:
    """True when `changed` is None, EMPTY, or entirely under `docs/plans/`.

    None or empty REFUSES deliberately: `git diff-tree -r <sha>` on a true (non-squash) merge
    commit lists nothing, and a fail-open there would reinstate the defect this gate exists to
    close (Decision 55 fail-closed posture) -- an unresolvable sha refuses for the same reason.
    A changed set confined to `docs/plans/` means the merge carries a plan document only, not the
    code its trailer names -- refuse so a plan-only merge cannot close recs it never implemented.
    A path matching PROOF_PATH_RE is a post-merge proof file (docs/contracts/post-merge-proof.yaml): a merge
    holding one is not plan-only, so its trailer reaches the Decision 201 acceptance gate.
    """
    if not changed:
        return True
    if any(PROOF_PATH_RE.match(path) for path in changed):
        return False
    return all(path.startswith(_PLAN_PREFIX) for path in changed)
