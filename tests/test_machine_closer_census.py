"""Census of every update_rec caller under scripts/ and src/ (Decision 201 reversal condition (b) made checkable).

CLOSERS is the one home of the list. A new or removed caller fails test_census_matches_pinned_closers, so the
verdict-less (residual) set can only shrink without a reviewed edit here. The census is lexical: a closer that
reaches update_rec under another name is not seen.
"""

from __future__ import annotations

import ast
from pathlib import Path

from scripts.ops_portal.closure_gate import bound_statuses

ROOT = Path(__file__).resolve().parents[1]

VERDICT_BOUND = "verdict_bound"
RESIDUAL = "residual"
NON_CLOSING = "non_closing"

CLOSERS: dict[str, str] = {
    "scripts/ops_portal/ci_rca_lifecycle.py": VERDICT_BOUND,
    "scripts/ci_rca/inactivity_sweep.py": VERDICT_BOUND,
    "scripts/checks/_budget_recs.py": NON_CLOSING,
    "scripts/convergence_health/budget_ingest.py": NON_CLOSING,
    "scripts/convergence_health/sensor_liveness.py": NON_CLOSING,
    "scripts/ops_portal/ci_rca_runtime.py": NON_CLOSING,
    "scripts/ci_rca/class_tally.py": NON_CLOSING,
    "scripts/ops_portal/rec_pause.py": NON_CLOSING,
    "scripts/telemetry_verify/alarms.py": NON_CLOSING,
    "scripts/backlog_health/escalate.py": RESIDUAL,
    "scripts/checks/decisions/append_only_census_recs.py": RESIDUAL,
    "scripts/ci/actions_capacity_alarm.py": RESIDUAL,
    "scripts/ci_rca/probe_health.py": RESIDUAL,
    "scripts/convergence_health/code_drift.py": RESIDUAL,
    "scripts/convergence_health/dispatch_integrity.py": RESIDUAL,
    "scripts/convergence_health/escalate.py": RESIDUAL,
    "scripts/cost_reconciliation.py": RESIDUAL,
    "scripts/ops_data_portal.py": RESIDUAL,
    "scripts/ops_portal/cli.py": RESIDUAL,
    "scripts/ops_portal/maintenance_ops.py": RESIDUAL,
    "scripts/preflight/ci_rca_gauges.py": RESIDUAL,
    "scripts/rec_episode.py": RESIDUAL,
    "scripts/rec_episode_dedupe.py": RESIDUAL,
}


def _parse(path: Path) -> ast.AST | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return None


def _is_update_rec(call: ast.Call) -> bool:
    func = call.func
    return (isinstance(func, ast.Name) and func.id == "update_rec") or (
        isinstance(func, ast.Attribute) and func.attr == "update_rec"
    )


def _calls(tree: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)]


def _census() -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}
    for base in ("scripts", "src"):
        for path in sorted((ROOT / base).rglob("*.py")):
            tree = _parse(path)
            if tree is None:
                continue
            if any(_is_update_rec(c) or any(k.arg == "build_close" for k in c.keywords) for c in _calls(tree)):
                found[path.relative_to(ROOT).as_posix()] = tree
    return found


def test_census_matches_pinned_closers() -> None:
    found = set(_census())
    unlisted, stale = sorted(found - set(CLOSERS)), sorted(set(CLOSERS) - found)
    assert not unlisted and not stale, (
        f"update_rec callers not listed in CLOSERS: {unlisted}; listed but no longer calling: {stale}. "
        "Classify a new closer verdict_bound (passes an acceptance_verdict record) or residual (owner rec-6403)."
    )


def test_verdict_bound_closers_pass_a_record() -> None:
    trees = _census()
    for rel, kind in CLOSERS.items():
        if kind != VERDICT_BOUND:
            continue
        keywords = {k.arg for c in _calls(trees[rel]) if _is_update_rec(c) for k in c.keywords}
        assert "acceptance_verdict" in keywords, f"{rel} is pinned verdict_bound but passes no acceptance_verdict record"


def test_non_closing_callers_write_no_bound_status() -> None:
    trees = _census()
    bound = bound_statuses()
    for rel, kind in CLOSERS.items():
        if kind != NON_CLOSING:
            continue
        literals = {n.value for n in ast.walk(trees[rel]) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        assert not literals & bound, f"{rel} is pinned non_closing but names {sorted(literals & bound)}"
