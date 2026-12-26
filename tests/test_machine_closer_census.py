"""Census of every update_rec caller under scripts/ and src/ (Decision 201 reversal condition (b) made checkable).

CLOSERS is the one home of the list. A new or removed caller fails test_census_matches_pinned_closers, and no caller
may close without a record. The census is lexical: a closer that reaches update_rec under another name is not seen
here, but update_rec itself refuses a move into a bound status with no record, which ends the gap Decision 308 cl.4
left with rec-6403.
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from unittest.mock import MagicMock, patch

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


def _refused_row(source: str, context: str = "c", title: str = "t") -> dict[str, Any]:
    return {"id": "rec-77", "source": source, "status": "open", "context": context, "title": title, "file": "f"}


def _backlog() -> Any:
    from scripts.backlog_health import escalate

    with patch.object(escalate, "build_findings", return_value={s: [] for s in escalate.ALL_SOURCES}):
        return escalate.run_all_episodes({}, {}, [_refused_row(escalate.ALL_SOURCES[0])])


def _capacity() -> Any:
    from scripts.ci import actions_capacity_alarm as mod

    contract = MagicMock(trigger_response="r")
    contract.validity.min_evaluated_hours_24h = 0
    row = _refused_row(mod.ALARM_SOURCE, context="class=capacity_breach breaching_hours=x")
    with patch.object(mod, "breaching_hours", return_value=[]), patch.object(mod, "class_clear", return_value=True):
        return mod.act(MagicMock(verdict="green"), [], contract, datetime.now(timezone.utc), "u", rows=[row])


def _convergence() -> Any:
    from scripts.convergence_health.escalate import escalate

    with patch("scripts.convergence_health.escalate.over_threshold", return_value=False):
        return escalate(MagicMock(), open_recs=[_refused_row("tf_convergence_stale")])


def _code_drift() -> Any:
    from scripts.convergence_health import code_drift

    with (
        patch.object(code_drift, "ducklake_stale_functions", return_value=([], "sha", "")),
        patch.object(code_drift, "prod_stale_functions", return_value=([], "sha", "")),
    ):
        with pytest.raises(AcceptanceVerdictRefused, match="rec-77"):
            code_drift.detect_ducklake_code_drift(open_recs=[_refused_row("ducklake_code_drift")])
        return code_drift.detect_prod_code_drift(open_recs=[_refused_row("prod_code_drift")])


def _dispatch() -> Any:
    from scripts.convergence_health import dispatch_integrity as mod

    row = _refused_row(mod.SOURCE, title=mod._TITLES[mod.BLIND], context=f"class={mod.BLIND}")
    row["acceptance"] = mod.acceptance_for(mod.BLIND)
    with patch.object(mod, "_class_matches", return_value=lambda rec: True):
        return mod._episode(mod.BLIND, False, [], None, [row])


def _cost() -> Any:
    from scripts import cost_reconciliation as mod

    with patch.object(mod, "find_open_cost_rec_for", return_value="rec-77"):
        return mod.main(["--invoice", "tests/fixtures/cost_reconciliation/snapshot_clean.json", "--month", "2026-06"])


def _probe_health() -> Any:
    from scripts.ci_rca import probe_health as mod

    with patch.object(mod, "find_open_probe_health_rec", return_value={"id": "rec-77"}):
        return mod.escalate(0, 100, 0.0, [])


def _dedup_gauge() -> Any:
    from scripts.preflight import ci_rca_gauges as mod

    with patch.object(mod, "find_open_dedup_effectiveness_rec", return_value={"id": "rec-77"}):
        return mod._escalate_dedup_effectiveness("ok", [], {"total_fingerprinted": 0, "effectiveness": 1.0})


def _sweep() -> Any:
    from scripts.ci_rca import inactivity_sweep as mod

    with (
        patch.object(mod, "list_open_ci_rca_recs", return_value=[]),
        patch.object(mod, "find_inactive_recs", return_value=[{"id": "rec-77"}]),
    ):
        return mod.main([])


def _decision_census() -> Any:
    from scripts.checks.decisions import append_only_census_recs as mod

    merge = "a" * 40
    row = {**_refused_row(mod.SOURCE, title=f"merge={merge}", context=f"merge={merge}"), "acceptance": f"merge={merge}"}
    result = {"open": [], "replayed": [merge], "ledger_defects": []}
    with patch.object(mod, "load_result", return_value=result):
        return mod.main(["--file", "x"], rows=[row])


def _episode() -> Any:
    from scripts.rec_episode import run_episode

    close = {"status": "closed", "resolution": "r"}
    return run_episode(
        source="x",
        over_threshold=False,
        build_fields=dict,
        build_update=lambda e: None,
        build_close=lambda e: close,
        rows=[_refused_row("x")],
    )


# One driver per basis-bound closer: it reaches a close of rec-77 that update_rec's gate refuses.
REFUSED_CLOSE_DRIVERS: dict[str, Callable[[], Any]] = {
    "scripts/ci_rca/inactivity_sweep.py": _sweep,
    "scripts/ci_rca/probe_health.py": _probe_health,
    "scripts/preflight/ci_rca_gauges.py": _dedup_gauge,
    "scripts/cost_reconciliation.py": _cost,
    "scripts/rec_episode.py": _episode,
    "scripts/checks/decisions/append_only_census_recs.py": _decision_census,
    "scripts/backlog_health/escalate.py": _backlog,
    "scripts/ci/actions_capacity_alarm.py": _capacity,
    "scripts/convergence_health/code_drift.py": _code_drift,
    "scripts/convergence_health/dispatch_integrity.py": _dispatch,
    "scripts/convergence_health/escalate.py": _convergence,
}


def test_refused_close_drivers_cover_every_basis_bound_closer() -> None:
    assert set(REFUSED_CLOSE_DRIVERS) == {rel for rel, kind in CLOSERS.items() if kind == BASIS_BOUND}


@pytest.mark.parametrize("module", sorted(REFUSED_CLOSE_DRIVERS))
def test_a_refused_close_ends_red_and_named(
    module: str, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    raised = ""
    with patch("scripts.ops_data_portal.update_rec", side_effect=AcceptanceVerdictRefused("rec-77: refused")) as update:
        try:
            code = REFUSED_CLOSE_DRIVERS[module]()
        except AcceptanceVerdictRefused as exc:
            code, raised = 1, str(exc)
    assert update.called, f"{module}: the driver never reached a close"
    assert code == 1, f"{module}: a refused close ended green ({code!r})"
    out, err = capsys.readouterr()
    assert "rec-77" in raised + out + err + caplog.text
