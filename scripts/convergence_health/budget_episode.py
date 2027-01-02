"""One CI budget episode, built from what GitHub records about the run and the little the run may claim about itself.

The pull request's own code writes the budget block, and pr-validate also runs for a pull request from a fork. So a fork's
artifact is left out before it is downloaded, the run is identified by the artifact's `workflow_run` alone, and the one
piece of block text that reaches a rec, the dominant phase, must have the shape of a check's name. A pull request from
this repository can still misreport its own run's outcome, times and phase.
"""

from __future__ import annotations

import re
from typing import Any

_PHASE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,99}")


def from_fork(artifact: dict[str, Any]) -> bool:
    """Whether the artifact's run came from another repository; one whose repository is gone (null) counts as another."""
    run = artifact.get("workflow_run") or {}
    if not isinstance(run.get("repository_id"), int) or "head_repository_id" not in run:
        raise ValueError("the artifact listing does not say which repository the run came from")
    return run["head_repository_id"] != run["repository_id"]


def is_phase_name(name: Any) -> bool:
    """Whether this text has the shape of a check name, so it may reach a rec."""
    return isinstance(name, str) and bool(_PHASE_NAME.fullmatch(name))


def _phase(claimed: Any, artifact_id: Any) -> str:
    name = str(claimed or "unknown")
    if is_phase_name(name):
        return name
    print(f"[convergence_health] budget_ingest: artifact {artifact_id} names no usable phase; filed as unknown")
    return "unknown"


def episode_from(budget: dict[str, Any], artifact: dict[str, Any], repository: str) -> dict[str, Any]:
    """Normalise one budget block plus its artifact envelope into an episode record.

    `dominant_phase` degrades to "unknown" exactly as _file_budget_breach_rec's `dedup_phase` does, so both filing paths
    key on the same string.
    """
    run = artifact.get("workflow_run") or {}
    return {
        "branch": str(run.get("head_branch") or "unknown"),
        "dominant_phase": _phase(budget.get("dominant_phase"), artifact.get("id")),
        "outcome": str(budget.get("outcome") or "unknown"),
        "elapsed_s": float(budget.get("elapsed_s") or 0.0),
        "limit_s": float(budget.get("limit_s") or 0.0),
        "run_id": str(run.get("id") or "unknown"),
        "repository": repository,
        "head_sha": str(run.get("head_sha") or "unknown"),
        "artifact_id": artifact.get("id"),
        "created_at": str(artifact.get("created_at") or ""),
    }
