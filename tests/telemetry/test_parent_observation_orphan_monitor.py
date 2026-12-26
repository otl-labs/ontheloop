"""rec-4101's orphan monitor: orphans are flagged only in quiescent trees (PLAN-telemetry-verification-monitor, VP step 6)."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from typing import Any, Callable

import pytest

from scripts.telemetry_verify import monitor, orphans
from scripts.telemetry_verify.joins import load_telemetry_joins
from src.common import ducklake_event_reads as ev
from src.common.ducklake_event_read_verbs import IDLE_THRESHOLD_SECONDS
from tests.fixtures import telemetry_golden_chain as g

duckdb = pytest.importorskip("duckdb", reason="env: duckdb is not installed in the fast tier")

TREES = ["corpus:subagent_sync", "corpus:resume_after_interrupt"]
DAY = {"day_from": "2026-01-01", "day_to": "2026-01-01"}
OBS_JOIN = "parent_observation_id_join_observations_self_tree"
SESSION_JOIN = "parent_session_id_join_sessions_self_spawn"
FK_JOIN = "session_id_join_telemetry_sessions_to_observations"
PLANTS = {
    OBS_JOIN: ("telemetry_observations", {"event_id": "orphan-o", "parent_observation_id": "missing-observation"}),
    SESSION_JOIN: (
        "telemetry_sessions",
        {"event_id": "orphan-s", "session_id": "orphan-child", "parent_session_id": "missing-session"},
    ),
    FK_JOIN: ("telemetry_observations", {"event_id": "orphan-f", "session_id": "unknown-session"}),
}


def _world() -> tuple[Any, dict[str, tuple[str, str]], datetime]:
    con = g.open_catalog()
    projects = g.load_world(con, TREES)
    rows = g.stored_rows(con)
    last = max(r["event_timestamp"] for t in g.TABLES for r in rows[t] if r["project_id"] == projects[TREES[0]][0])
    return con, projects, last


def _named(con: Any):
    return lambda verb, **params: g.run_verb(con, verb, **params)


def _counts(con: Any, as_of: datetime) -> dict[str, dict[str, Any]]:
    verb = g.run_verb(con, "telemetry_orphan_counts", as_of=as_of.isoformat(), **DAY)
    independent = orphans.orphan_counts(
        g.stored_rows(con), load_telemetry_joins(), as_of, IDLE_THRESHOLD_SECONDS, {p[0]: "real" for p in _projects(con)}
    )
    return {"verb": {r["join_id"]: r for r in verb}, "independent": {r["join_id"]: r for r in independent}}


def _projects(con: Any) -> list[tuple[str]]:
    return con.execute(f"SELECT DISTINCT project_id FROM {g.db.ALIAS}.telemetry_sessions").fetchall()


def test_orphan_parent_flagged_only_in_quiescent_trees() -> None:
    con, projects, last = _world()
    pid = projects[TREES[0]][0]
    clean = _counts(con, last + timedelta(days=2))
    assert all(r["orphans_quiescent"] == r["orphans_pending"] == 0 for r in clean["verb"].values())
    for join_id, (table, replace) in PLANTS.items():
        g.clone_row(con, table, pid, replace)
    exact = last + timedelta(seconds=IDLE_THRESHOLD_SECONDS)
    for name, counts in _counts(con, exact).items():
        for join_id in PLANTS:
            assert (counts[join_id]["orphans_quiescent"], counts[join_id]["orphans_pending"]) == (0, 1), (name, join_id)
    for name, counts in _counts(con, exact + timedelta(seconds=1)).items():
        for join_id in PLANTS:
            assert (counts[join_id]["orphans_quiescent"], counts[join_id]["orphans_pending"]) == (1, 0), (name, join_id)
        assert counts[OBS_JOIN]["trees_quiescent"] >= 1


def _run(con: Any, as_of: datetime) -> monitor.MonitorReport:
    return monitor.run_monitor(
        _named(con),
        lambda: ev.describe_all(),
        quiet_day="2026-01-02",
        as_of=as_of,
        budget=monitor.Budget(2000, lambda: 0.0),
    )


def test_the_monitor_alarms_a_quiescent_orphan_and_counts_a_pending_one() -> None:
    con, projects, last = _world()
    pid = projects[TREES[0]][0]
    for table, replace in PLANTS.values():
        g.clone_row(con, table, pid, replace)
    pending = _run(con, last + timedelta(seconds=IDLE_THRESHOLD_SECONDS))
    assert pending.orphan_pending == len(PLANTS) and not [c for c in pending.findings() if c.startswith("orphan_")]
    quiescent = _run(con, last + timedelta(days=2))
    found = quiescent.findings()
    assert all(found[f"orphan_quiescent:{join}"] == 1 for join in PLANTS)
    assert not [c for c in found if c.startswith("orphan_undercount")] and quiescent.orphan_pending == 0


def test_an_orphan_the_verb_misses_is_an_undercount() -> None:
    con, projects, last = _world()
    for table, replace in PLANTS.values():
        g.clone_row(con, table, projects[TREES[0]][0], replace)

    def blind(verb: str, **params: Any) -> list[dict[str, Any]]:
        rows = g.run_verb(con, verb, **params)
        if verb != "telemetry_orphan_counts":
            return rows
        return [{**r, "orphans_quiescent": 0} for r in rows]

    report = monitor.run_monitor(
        blind,
        lambda: ev.describe_all(),
        quiet_day="2026-01-02",
        as_of=last + timedelta(days=2),
        budget=monitor.Budget(2000, lambda: 0.0),
    )
    assert report.findings()[f"orphan_undercount:{OBS_JOIN}"] == 1


def test_a_rootless_tree_is_reported_never_alarmed() -> None:
    con, projects, last = _world()
    con.execute(f"DELETE FROM {g.db.ALIAS}.telemetry_sessions WHERE project_id = ?", [projects[TREES[0]][0]])
    report = _run(con, last + timedelta(days=2))
    assert report.rootless_trees == 1 and report.quiet == 1
    assert not [c for c in report.findings() if c.startswith(("orphan_undercount", "rederivation"))]


def _signed_by_two(others: Callable[[str, bool], bool], *, twice: bool = False) -> monitor.MonitorReport:
    """The monitor over one tree appended through append_events, with the rows *others* picks signed by a second tenant.

    *others* reads the table and whether the row belongs to a child session. With *twice* the first tenant signs those too.
    """
    con = g.open_catalog()
    signers = [(g.TENANT, "01BX5ZZKBKACTAV9WEVGE00001"), ("01BX5ZZKBKACTAV9WEVGE00009", "01BX5ZZKBKACTAV9WEVGE00002")]
    g.db.insert_projects(
        con, [{"tenant_id": t, "project_id": p, "project_ref": "example/project", "purpose": "real"} for t, p in signers]
    )
    result = g.hold_back(g.emit(TREES[0]))
    children = {r["entity_ref"] for r in result.sessions if r.get("parent_session_ref")}
    last = g.latest_event(result)
    for table, rows in result.batches:
        own = "entity_ref" if table == "telemetry_sessions" else "session_ref"
        picked = [r for r in rows if others(table, r[own] in children)]
        rest = rows if twice else [r for r in rows if r not in picked]
        for (tenant, project), batch in zip(signers, (rest, picked), strict=True):
            if batch:
                spec, now = g.specs()[table], last + timedelta(seconds=1)
                g.append_events(
                    con, spec, copy.deepcopy(batch), tenant_id=tenant, project_id=project, catalog=g.db.ALIAS, now=now
                )
    return _run(con, last + timedelta(days=2))


def _orphans(report: monitor.MonitorReport) -> dict[str, int]:
    return {c.split(":")[1]: n for c, n in report.findings().items() if c.startswith("orphan_quiescent:")}


def test_a_tree_signed_from_two_tenants_shows_as_orphans_and_a_rootless_tree() -> None:
    """What tenant-id.yaml says of a part that lacks the root session: a child session's, or the root's observations."""
    whole = _signed_by_two(lambda table, child: False)
    assert (whole.roots, whole.rootless_trees, _orphans(whole)) == (1, 0, {})
    child = _signed_by_two(lambda table, child: child)
    assert (child.roots, child.rootless_trees) == (1, 1) and _orphans(child)[SESSION_JOIN] == 1
    observations = _signed_by_two(lambda table, child: table == "telemetry_observations" and not child)
    assert (observations.roots, observations.rootless_trees) == (1, 1) and _orphans(observations)[FK_JOIN] >= 1


def test_a_root_signed_by_two_tenants_gives_two_roots_and_no_excess() -> None:
    """What tenant-id.yaml says neither count shows: each part is whole, with a root of its own (rec-7212)."""
    for others in (lambda table, child: True, lambda table, child: not child):
        report = _signed_by_two(others, twice=True)
        assert (report.roots, report.rootless_trees, _orphans(report)) == (2, 0, {})
