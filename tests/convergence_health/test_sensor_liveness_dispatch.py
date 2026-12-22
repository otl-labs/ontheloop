"""Mirror test for scripts/convergence_health/sensor_liveness_dispatch.py (PLAN-scheduled-workflow-dispatch PR 2).

rec-5126 adds the tight liveness floor nodes below; they read config/lambda/scheduled_workflow_dispatcher/schedules.yaml, the
register whose `liveness_floor: tight` rows they pin."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest

from scripts.convergence_health import sensor_liveness as sl
from scripts.convergence_health import sensor_liveness_dispatch as sld
from scripts.convergence_health.sensor_liveness_success import assess_success_leg

API = "https://api.github.com/repos/x/y"
BOT = "otl-workflow-dispatcher[bot]"
LOOP = "terraform-drift.yml"
NOW = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)


def _run(run_id: int, created: str, login: str = BOT, branch: str = "main") -> dict[str, Any]:
    return {"id": run_id, "created_at": created, "actor": {"login": login}, "head_branch": branch}


def _caller(schedule: Any, dispatch: Any) -> tuple[Callable[[str], Any], list[str]]:
    seen: list[str] = []

    def caller(url: str) -> Any:
        seen.append(url)
        value = dispatch if "event=workflow_dispatch" in url else schedule
        if value is None:
            return None
        return {"workflow_runs": value}

    return caller, seen


SCHEDULE = {"id": 1, "created_at": "2026-11-16T10:00:00Z"}


def test_newer_bot_run_wins() -> None:
    caller, _ = _caller([], [_run(2, "2026-11-16T11:00:00Z")])
    assert sld.newer_cadence_run(SCHEDULE, LOOP, caller, API)["id"] == 2


def test_newer_schedule_run_wins() -> None:
    caller, _ = _caller([], [_run(2, "2026-11-16T09:00:00Z")])
    assert sld.newer_cadence_run(SCHEDULE, LOOP, caller, API) is SCHEDULE


def test_non_register_loop_makes_no_call() -> None:
    caller, seen = _caller([], [])
    assert sld.newer_cadence_run(SCHEDULE, "reconcile.yml", caller, API) is SCHEDULE
    assert seen == []


def test_dead_dispatch_query_raises() -> None:
    caller, _ = _caller([], None)
    with pytest.raises(RuntimeError, match="Decision 55"):
        sld.newer_cadence_run(SCHEDULE, LOOP, caller, API)


@pytest.mark.parametrize(
    "run", [_run(3, "2026-11-16T11:00:00Z", login="someone"), _run(3, "2026-11-16T11:00:00Z", branch="dev")]
)
def test_other_actor_or_branch_earns_no_credit(run: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    caller, _ = _caller([], [run])
    assert sld.newer_cadence_run(SCHEDULE, LOOP, caller, API) is SCHEDULE
    assert "earns no cadence credit" in capsys.readouterr().out


def test_no_schedule_run_takes_bot_run_or_none() -> None:
    caller, _ = _caller([], [_run(4, "2026-11-16T11:00:00Z")])
    assert sld.newer_cadence_run(None, LOOP, caller, API)["id"] == 4
    caller, _ = _caller([], [])
    assert sld.newer_cadence_run(None, LOOP, caller, API) is None


def test_query_quotes_bot_and_carries_suffix() -> None:
    caller, seen = _caller([], [])
    sld.newer_cadence_run(SCHEDULE, LOOP, caller, API, query_suffix="&status=success")
    quoted = "otl-workflow-dispatcher%5Bbot%5D"
    assert seen == [f"{API}/actions/workflows/{LOOP}/runs?event=workflow_dispatch&actor={quoted}&status=success&per_page=5"]


def test_explicit_register_is_used() -> None:
    register = {"app": {"bot_login": "x[bot]"}, "schedules": {"a": {"workflow": "a.yml"}}}
    caller, seen = _caller([], [])
    assert sld.newer_cadence_run(SCHEDULE, LOOP, caller, API, register=register) is SCHEDULE
    assert seen == []


def test_assess_peer_anchors_on_the_bot_run() -> None:
    caller, _ = _caller([SCHEDULE], [_run(9, "2026-11-16T11:50:00Z")])
    runner = lambda cmd: ""  # noqa: E731
    info = sl._assess_peer(LOOP, ["17 * * * *"], caller, runner, NOW, API)
    assert info["anchor"] == "run:9"


def _aws_cron_period(expr: str) -> int:
    hour = re.fullmatch(r"cron\(\S+ (\S+) \S+ \S+ \S+ \S+\)", expr).group(1)
    if hour == "*":
        return 3600
    return int(hour.split("/")[1]) * 3600 if "/" in hour else 86400


def _tight_rows() -> list[dict[str, Any]]:
    return [row for row in sld.load_register()["schedules"].values() if row.get("liveness_floor") == "tight"]


def _period(workflow: str) -> int:
    return min(sl.cron_period_seconds(c) for c in sl.derive_scheduled_peers()[workflow])


def test_dispatched_loops_use_the_tightened_floor() -> None:
    peers = sl.derive_scheduled_peers()
    tight = {row["workflow"]: row for row in _tight_rows()}
    assert {"terraform-drift.yml", "convergence-health.yml", "main-canary.yml", "terraform-bootstrap-apply.yml"} <= set(tight)
    caller = _age_caller(dict.fromkeys(peers, 0.1))
    runner = lambda cmd: ""  # noqa: E731
    for workflow, row in tight.items():
        assert _aws_cron_period(row["aws_cron"]) == _period(workflow)
        shared = min(sl.staleness_threshold_seconds(c) for c in peers[workflow])
        info = sl._assess_peer(workflow, peers[workflow], caller, runner, NOW, API)
        expected = min(shared, 2 * _period(workflow) + 3600)
        assert info["threshold_seconds"] == expected <= shared
        if 2 * _period(workflow) + 3600 < shared:
            assert info["threshold_seconds"] < shared
        assert assess_success_leg(workflow, peers[workflow], caller, runner, NOW, API)["threshold_seconds"] == shared
    others = [w for w in peers if w not in tight and _period(w) == 3600]
    assert others, "no non-tight hourly peer to compare against"
    other = sl._assess_peer(others[0], peers[others[0]], caller, runner, NOW, API)
    assert other["threshold_seconds"] == sl.staleness_threshold_seconds(peers[others[0]][0])


def _reg(**floors: Any) -> dict[str, Any]:
    schedules = {name: {"workflow": f"{name}.yml", **floor} for name, floor in floors.items()}
    return {"app": {"bot_login": BOT}, "schedules": schedules}


def test_tight_floor_boundary() -> None:
    hourly = _reg(a={"liveness_floor": "tight"})
    assert sld.cadence_floor("a.yml", 86400, 3600, register=hourly) == 10800
    assert sl._bucket_for(10799, 10800) == 0
    assert sl._bucket_for(10800, 10800) == 1
    assert sld.cadence_floor("a.yml", 86400, 10800, register=hourly) == 25200
    assert sld.cadence_floor("b.yml", 86400, 3600, register=hourly) == 86400
    assert sld.cadence_floor("a.yml", 86400, 3600, "&status=success", register=hourly) == 86400


def test_tight_floor_never_loosens() -> None:
    weekly = sl.staleness_threshold_seconds("0 6 * * 1")
    reg = _reg(a={"liveness_floor": "tight"})
    assert sld.cadence_floor("a.yml", weekly, 7 * 86400, register=reg) == weekly


@pytest.mark.parametrize(
    "register,loop",
    [
        (_reg(a={"liveness_floor": "loose"}), "a.yml"),
        (_reg(a={"liveness_floor": None}), "a.yml"),
        (_reg(a={"liveness_floor": "tight"}, b={"liveness_floor": "loose"}), "a.yml"),
        (_reg(a={}, b={}) | {"schedules": {"a": {"workflow": "x.yml"}, "b": {"workflow": "x.yml"}}}, "y.yml"),
    ],
)
def test_bad_register_rows_raise(register: dict[str, Any], loop: str) -> None:
    with pytest.raises(ValueError):
        sld.cadence_floor(loop, 86400, 3600, register=register)


def _age_caller(ages: dict[str, float]) -> Callable[[str], Any]:
    def caller(url: str) -> Any:
        if url.endswith("/workflows?per_page=100"):
            return {"workflows": []}
        if "event=workflow_dispatch" in url:
            return {"workflow_runs": []}
        loop = re.search(r"/workflows/([^/]+)/runs", url).group(1)
        created = (NOW - timedelta(hours=ages[loop])).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"workflow_runs": [{"id": 7, "created_at": created, "head_branch": "main"}]}

    return caller


def _real_peers() -> dict[str, list[str]]:
    peers = sl.derive_scheduled_peers()
    return {w: peers[w] for w in ("terraform-drift.yml", "convergence-health.yml", "main-canary.yml")}


@pytest.mark.parametrize(
    "workflow,hours", [("terraform-drift.yml", 2.9), ("convergence-health.yml", 2.9), ("main-canary.yml", 6.9)]
)
def test_measured_dispatched_gaps_raise_no_alarm(workflow: str, hours: float) -> None:
    peers = _real_peers()
    ages = {w: (hours if w == workflow else 0.1) for w in peers}
    filed: list[Any] = []
    result = sl.detect_stale_loops(
        peers=peers,
        now=NOW,
        gh_caller=_age_caller(ages),
        open_recs=[],
        resolved_recs=[],
        portal_caller=lambda *a, **k: filed.append(a),
    )
    assert result["stale"] == [] and result["stale_success"] == [] and filed == []


def test_fleet_of_tight_loops_alarms_on_the_tight_floor() -> None:
    peers = _real_peers()
    ages = {"terraform-drift.yml": 3.5, "convergence-health.yml": 3.5, "main-canary.yml": 7.5}
    calls: list[tuple[Any, ...]] = []

    def portal(action: str, fields: dict[str, Any], *rest: Any) -> Any:
        calls.append((action, fields))
        return {"id": "rec-x"}

    result = sl.detect_stale_loops(
        peers=peers, now=NOW, gh_caller=_age_caller(ages), open_recs=[], resolved_recs=[], portal_caller=portal
    )
    assert result["fleet_collapse"] is True and result["stale_success"] == []
    assert len(calls) == 1 and "Loop: __fleet__" in calls[0][1]["title"] and "Bucket: 1." in calls[0][1]["title"]
