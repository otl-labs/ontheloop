"""Retired recommendation executor (Decision 247; rec-5868 deletes it).

Lazy package: importing a submodule no longer imports every sibling (rec-5866). The names below stay
reachable as ``from scripts.executor import X`` for the retired executor's own callers and tests only;
live code must not import this package (tests/checks/deps/test_no_retired_executor_imports.py).
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, str] = {
    "AcceptanceCommandError": "scripts.executor.errors",
    "AcceptanceFeasibility": "scripts.executor.acceptance_lint",
    "CIFailureCategory": "scripts.executor.errors",
    "CheckpointError": "scripts.executor.errors",
    "ExecutionPlan": "scripts.executor.plan",
    "ExecutorError": "scripts.executor.errors",
    "MergeFailureReason": "scripts.executor.errors",
    "PlanParseError": "scripts.executor.errors",
    "PlanStep": "scripts.executor.plan",
    "TriageResult": "scripts.executor.ci_triage",
    "_append_step_telemetry": "scripts.executor.step_runner",
    "_code_review_gate": "scripts.executor.postflight",
    "_commits_ahead_of_main": "scripts.executor.postflight",
    "_create_postmortem_recommendation": "scripts.executor.jsonl_store",
    "_fix_ci_failure": "scripts.executor.postflight",
    "_fix_code_review_findings": "scripts.executor.postflight",
    "_handle_failure": "scripts.executor.postflight",
    "_reset_rec_status": "scripts.executor.jsonl_store",
    "_scope_drift_check": "scripts.executor.postflight",
    "auto_format_test_files": "scripts.executor.formatters",
    "cleanup_after_merge": "scripts.executor.postflight",
    "commit_step": "scripts.executor.step_runner",
    "critique_plan": "scripts.executor.plan",
    "escalate_implementation_model": "scripts.executor.model_routing",
    "escalate_planning_model": "scripts.executor.model_routing",
    "execute_batch": "scripts.executor.batch",
    "execute_compound": "scripts.executor.batch",
    "execute_recommendation": "scripts.execute_recommendation",
    "finalize": "scripts.executor.postflight",
    "gather_step_context": "scripts.executor.step_runner",
    "generate_initial_plan": "scripts.executor.plan",
    "get_latest_plan": "scripts.executor.plan",
    "get_planning_model": "scripts.executor.model_routing",
    "implement_step": "scripts.executor.step_runner",
    "lint_acceptance_command": "scripts.executor.acceptance_lint",
    "load_all_recommendations": "scripts.executor.jsonl_store",
    "load_prompt": "scripts.executor.plan",
    "load_recommendation": "scripts.executor.jsonl_store",
    "merge_pr": "scripts.executor.postflight",
    "parse_steps_from_plan": "scripts.executor.plan",
    "refine_plan": "scripts.executor.plan",
    "run_acceptance": "scripts.executor.step_runner",
    "save_plan": "scripts.executor.plan",
    "select_next_batch": "scripts.executor.batch",
    "triage_ci_failure": "scripts.executor.ci_triage",
    "update_recommendation_status": "scripts.executor.jsonl_store",
    "validate_acceptance_feasibility": "scripts.executor.acceptance_lint",
    "wait_for_ci": "scripts.executor.postflight",
}

__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:
    module = _LAZY_EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value
