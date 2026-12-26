"""Census of every update_rec caller under scripts/ and src/ (Decision 201 reversal condition (b) made checkable).

CLOSERS is the one home of the list. A new or removed caller fails test_census_matches_pinned_closers, and no caller
may close without a record. The census is lexical: a closer that reaches update_rec under another name is not seen
here, but update_rec itself refuses a move into a bound status with no record, which ends the gap Decision 308 cl.4
left with rec-6403.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused, assert_closure_basis, bound_statuses
from scripts.ops_portal.registered_probes import _registered_probes

ROOT = Path(__file__).resolve().parents[1]

VERDICT_BOUND = "verdict_bound"
BASIS_BOUND = "basis_bound"
ATTESTED = "attested"
NON_CLOSING = "non_closing"
CLASSES = frozenset({VERDICT_BOUND, BASIS_BOUND, ATTESTED, NON_CLOSING})

_MAINTENANCE = "scripts/ops_portal/maintenance_ops.py"

CLOSERS: dict[str, str] = {
    "scripts/ops_portal/ci_rca_lifecycle.py": VERDICT_BOUND,
    "scripts/ops_portal/cli.py": ATTESTED,
    "scripts/ci_rca/inactivity_sweep.py": BASIS_BOUND,
    "scripts/ci_rca/probe_health.py": BASIS_BOUND,
    "scripts/preflight/ci_rca_gauges.py": BASIS_BOUND,
    "scripts/cost_reconciliation.py": BASIS_BOUND,
    "scripts/rec_episode.py": BASIS_BOUND,
    "scripts/checks/decisions/append_only_census_recs.py": BASIS_BOUND,
    "scripts/backlog_health/escalate.py": BASIS_BOUND,
    "scripts/ci/actions_capacity_alarm.py": BASIS_BOUND,
    "scripts/convergence_health/code_drift.py": BASIS_BOUND,
    "scripts/convergence_health/dispatch_integrity.py": BASIS_BOUND,
    "scripts/convergence_health/escalate.py": BASIS_BOUND,
    "scripts/checks/_budget_recs.py": NON_CLOSING,
    "scripts/convergence_health/budget_ingest.py": NON_CLOSING,
    "scripts/convergence_health/sensor_liveness.py": NON_CLOSING,
    "scripts/ops_portal/ci_rca_runtime.py": NON_CLOSING,
    "scripts/ci_rca/class_tally.py": NON_CLOSING,
    "scripts/ops_portal/rec_pause.py": NON_CLOSING,
    "scripts/ops_portal/awaiting_proof_tag.py": NON_CLOSING,
    "scripts/telemetry_verify/alarms.py": NON_CLOSING,
    _MAINTENANCE: NON_CLOSING,
}

# The sources each module whose close passes monitor_cleared (itself or through run_episode's build_close) closes.
MONITOR_SOURCES: dict[str, tuple[str, ...]] = {
    "scripts/backlog_health/escalate.py": (
        "backlog_health_vacuous_probe",
        "backlog_health_acceptance_quality",
        "backlog_health_dependency_ref",
        "backlog_health_premise_dead",
    ),
    "scripts/ci_rca/probe_health.py": ("ci_rca_probe_health",),
    "scripts/preflight/ci_rca_gauges.py": ("ci_rca",),
    "scripts/ci/actions_capacity_alarm.py": ("actions_capacity",),
    "scripts/convergence_health/escalate.py": ("tf_convergence_stale",),
    "scripts/convergence_health/code_drift.py": ("ducklake_code_drift", "prod_code_drift"),
    "scripts/convergence_health/dispatch_integrity.py": ("workflow_dispatch_integrity",),
    "scripts/cost_reconciliation.py": ("cost_reconciliation",),
    "scripts/checks/decisions/append_only_census_recs.py": ("decision_census",),
}

RECORD_BUILDERS: dict[str, set[str]] = {
    "scripts/ops_portal/closure_verdict.py": {"attested_record_for"},
    "scripts/ci_rca/inactivity_sweep.py": {"basis_record_for"},
    "scripts/ci_rca/probe_health.py": {"basis_record_for"},
    "scripts/preflight/ci_rca_gauges.py": {"basis_record_for"},
    "scripts/cost_reconciliation.py": {"basis_record_for"},
    "scripts/rec_episode.py": {"basis_record_for"},
    "scripts/checks/decisions/append_only_census_recs.py": {"basis_record_for"},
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


def _trees() -> dict[str, ast.AST]:
    trees: dict[str, ast.AST] = {}
    for base in ("scripts", "src"):
        for path in sorted((ROOT / base).rglob("*.py")):
            tree = _parse(path)
            if tree is not None:
                trees[path.relative_to(ROOT).as_posix()] = tree
    return trees


def _census() -> dict[str, ast.AST]:
    return {
        rel: tree
        for rel, tree in _trees().items()
        if any(_is_update_rec(c) or any(k.arg == "build_close" for k in c.keywords) for c in _calls(tree))
    }


def _carries_record(tree: ast.AST, kind: str) -> bool:
    """True when some update_rec call passes a record, or the module reaches update_rec only through run_episode.

    A double-star argument counts for the attested class: test_closure_verdict.py proves cli_close_basis supplies one."""
    direct = [c for c in _calls(tree) if _is_update_rec(c)]
    if not direct:
        return any(k.arg == "build_close" for c in _calls(tree) for k in c.keywords)
    accepted = {"acceptance_verdict", None} if kind == ATTESTED else {"acceptance_verdict"}
    return any(k.arg in accepted for c in direct for k in c.keywords)


def test_census_matches_pinned_closers() -> None:
    found = set(_census())
    unlisted, stale = sorted(found - set(CLOSERS)), sorted(set(CLOSERS) - found)
    assert not unlisted and not stale, (
        f"update_rec callers not listed in CLOSERS: {unlisted}; listed but no longer calling: {stale}. "
        "Classify a new closer by the record it passes (verdict_bound, basis_bound or attested), or non_closing."
    )


def test_verdict_bound_closers_pass_a_record() -> None:
    trees = _census()
    for rel, kind in CLOSERS.items():
        if kind != NON_CLOSING:
            assert _carries_record(trees[rel], kind), f"{rel} is pinned {kind} but passes no acceptance_verdict record"


def test_non_closing_callers_write_no_bound_status() -> None:
    trees = _census()
    bound = bound_statuses()
    for rel, kind in CLOSERS.items():
        if kind != NON_CLOSING:
            continue
        if rel == _MAINTENANCE:
            # it names superseded for its self-test row, which it writes through _ducklake_write, not update_rec
            for call in [c for c in _calls(trees[rel]) if _is_update_rec(c)]:
                updates = call.args[1]
                assert isinstance(updates, ast.Dict), f"{rel} passes update_rec a non-literal update"
                keys = [k.value for k in updates.keys if isinstance(k, ast.Constant)]
                assert len(keys) == len(updates.keys) and "status" not in keys, f"{rel} writes a status"
            continue
        literals = {n.value for n in ast.walk(trees[rel]) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        assert not literals & bound, f"{rel} is pinned non_closing but names {sorted(literals & bound)}"


def test_every_closer_is_verdict_bound() -> None:
    assert set(CLOSERS.values()) <= CLASSES
    assert "RESIDUAL" not in globals()
    test_census_matches_pinned_closers()
    test_verdict_bound_closers_pass_a_record()
    with pytest.raises(AcceptanceVerdictRefused):
        assert_closure_basis({"status": "open"}, {"status": "closed"}, "rec-1", None, None)


def test_record_builders_are_pinned() -> None:
    found: dict[str, set[str]] = {}
    for rel, tree in _trees().items():
        for call in _calls(tree):
            name = getattr(call.func, "id", None) or getattr(call.func, "attr", None)
            if name in {"basis_record_for", "attested_record_for"}:
                found.setdefault(rel, set()).add(name)
    assert found == RECORD_BUILDERS


def test_workflow_closers_are_pinned() -> None:
    texts = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / ".github" / "workflows").glob("*.yml")}
    callers = {name for name, text in texts.items() if "update_rec(" in text}
    assert callers == {"dedup-probe.yml"}
    assert "acceptance_verdict" in texts["dedup-probe.yml"]


def test_monitor_sources_have_a_registered_probe() -> None:
    episode_users = {
        rel for rel, tree in _census().items() if any(k.arg == "build_close" for c in _calls(tree) for k in c.keywords)
    }
    # telemetry_verify/alarms.py hands run_episode a build_close it never calls, so it is non_closing
    assert {rel for rel in episode_users if CLOSERS[rel] != NON_CLOSING} <= set(MONITOR_SOURCES)
    assert "scripts/ci_rca/inactivity_sweep.py" not in MONITOR_SOURCES
    for module, sources in MONITOR_SOURCES.items():
        assert CLOSERS[module] == BASIS_BOUND, module
        for source in sources:
            assert _registered_probes(source), f"{module}: source {source!r} has no registered probe"
