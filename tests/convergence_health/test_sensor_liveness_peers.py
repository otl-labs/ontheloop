"""Per-peer isolation of the liveness sweep (rec-6000): scripts.convergence_health.sensor_liveness_peers."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import pytest

from scripts.convergence_health import sensor_liveness as sl

NOW = datetime(2026, 9, 7, 12, 0, 0, tzinfo=timezone.utc)
LOOP = "loop.yml"
CRON = "0 6 * * 1"  # weekly -> threshold 1209600s (14d), a clean power-of-two base for bucket math
THRESHOLD = sl.staleness_threshold_seconds(CRON)
PEERS = {LOOP: [CRON]}
_DEAD = object()


def _run(run_id: int, created_at: datetime) -> dict[str, Any]:
    return {"id": run_id, "created_at": created_at.strftime("%Y-%m-%dT%H:%M:%SZ")}


def _gh_caller(
    runs: Optional[dict[str, Any]] = None,
    states: Optional[dict[str, str]] = None,
    states_dead: bool = False,
    success_runs: Optional[dict[str, Any]] = None,  # unconfigured (None) mirrors `runs`
) -> Callable[[str], Any]:
    def caller(url: str) -> Any:
        if url.endswith("/workflows?per_page=100"):
            return (
                None
                if states_dead
                else {"workflows": [{"path": f".github/workflows/{n}", "state": s} for n, s in (states or {}).items()]}
            )
        match = re.search(r"/workflows/([^/]+)/runs", url)
        if match:
            loop = match.group(1)
            pool = success_runs if (success_runs is not None and "status=success" in url) else (runs or {})
            if loop not in pool:
                return {"workflow_runs": []}
            value = pool[loop]
            if value is _DEAD:
                return None
            return {"workflow_runs": [value] if value else []}
        return None

    return caller


def _git_runner(sha: str = "cafef00d", ts: int = 0, shallow: bool = False) -> Callable[[list[str]], str]:
    def runner(cmd: list[str]) -> str:
        if cmd[:2] == ["git", "rev-parse"]:
            return "true" if shallow else "false"
        if cmd[:2] == ["git", "log"]:
            return f"{sha} {ts}\n"
        return ""

    return runner


def _portal_spy() -> tuple[list[tuple[str, dict[str, Any]]], Callable[[str, dict[str, Any]], Any]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    def caller(action: str, fields: dict[str, Any]) -> Any:
        calls.append((action, dict(fields)))
        return f"rec-new-{len(calls)}" if action == "file" else None

    return calls, caller


FIRST, MID, LAST = "a.yml", "b.yml", "c.yml"


def test_one_unreadable_peer_does_not_abort_the_sweep() -> None:
    peers = {FIRST: [CRON], MID: [CRON], LAST: [CRON]}
    stale = _run(3, NOW - timedelta(seconds=THRESHOLD * 2))
    gh = _gh_caller(runs={FIRST: _DEAD, MID: _run(2, NOW), LAST: stale})
    calls, portal = _portal_spy()
    result = sl.detect_stale_loops(peers=peers, now=NOW, gh_caller=gh, open_recs=[], resolved_recs=[], portal_caller=portal)
    assert list(result["unreadable"]) == [FIRST]
    assert result["unreadable"][FIRST].startswith("RuntimeError: ") and "no payload" in result["unreadable"][FIRST]
    assert calls and all(c[0] == "file" and LAST in c[1]["title"] for c in calls)


def test_unreadable_is_empty_when_every_peer_reads() -> None:
    gh = _gh_caller(runs={LOOP: _run(1, NOW)})
    result = sl.detect_stale_loops(peers=PEERS, now=NOW, gh_caller=gh)
    assert result["unreadable"] == {} and result["stale"] == [] and result["stale_success"] == []


def test_dead_success_query_alone_makes_the_peer_unreadable() -> None:
    gh = _gh_caller(runs={LOOP: _run(1, NOW)}, success_runs={LOOP: _DEAD})
    result = sl.detect_stale_loops(peers=PEERS, now=NOW, gh_caller=gh, open_recs=[], resolved_recs=[])
    assert list(result["unreadable"]) == [LOOP]
    assert LOOP not in result["stale"] and LOOP not in result["stale_success"]


def test_fleet_threshold_ignores_an_unreadable_peer() -> None:
    old = NOW - timedelta(seconds=THRESHOLD * 2)
    peers = {"a.yml": [CRON], "b.yml": [CRON], "c.yml": [CRON], "d.yml": ["bogus cron"]}
    runs = {name: _run(i, old) for i, name in enumerate(["a.yml", "b.yml", "c.yml"], start=1)}
    runs["d.yml"] = _run(4, NOW)
    calls, portal = _portal_spy()
    result = sl.detect_stale_loops(
        peers=peers, now=NOW, gh_caller=_gh_caller(runs=runs), open_recs=[], resolved_recs=[], portal_caller=portal
    )
    assert list(result["unreadable"]) == ["d.yml"] and result["fleet_collapse"] is True
    assert calls and all("__fleet__" in c[1]["title"] for c in calls if c[0] == "file")


def test_probe_still_raises_on_an_unreadable_peer() -> None:
    gh = _gh_caller(runs={LOOP: _DEAD})
    with pytest.raises(RuntimeError, match="no payload"):
        sl.stale_peers_for_probe(peers=PEERS, now=NOW, gh_caller=gh)


class TestStalePeersForProbe:
    # --liveness-probe's backing oracle, exercised directly since main_liveness_probe (__main__.py)
    # is only a thin exception-to-exit-code wrapper around it.

    def test_fresh_peer_is_not_reported_stale(self) -> None:
        gh = _gh_caller(runs={LOOP: _run(1, NOW)})
        assert sl.stale_peers_for_probe(peers=PEERS, now=NOW, gh_caller=gh) == []

    def test_stale_peer_is_reported(self) -> None:
        created_at = NOW - timedelta(seconds=THRESHOLD * 2)
        gh = _gh_caller(runs={LOOP: _run(1, created_at)})
        assert sl.stale_peers_for_probe(peers=PEERS, now=NOW, gh_caller=gh) == [LOOP]

    def test_named_workflow_narrows_to_one_peer(self) -> None:
        peers = {"a.yml": [CRON], "b.yml": [CRON]}
        created_at = NOW - timedelta(seconds=THRESHOLD * 2)
        gh = _gh_caller(runs={"a.yml": _run(1, created_at), "b.yml": _run(2, NOW)})
        assert sl.stale_peers_for_probe("a.yml", peers=peers, now=NOW, gh_caller=gh) == ["a.yml"]

    def test_unknown_workflow_raises(self) -> None:
        with pytest.raises(ValueError, match="not a derived scheduled peer"):
            sl.stale_peers_for_probe("nope.yml", peers=PEERS, now=NOW, gh_caller=_gh_caller())

    def test_defaults_peers_and_now_when_omitted(self) -> None:
        # peers=None derives from the live tree; now=None defaults to the real clock -- both
        # exercised together against a live-tree workflow.
        gh = _gh_caller(runs={"convergence-health.yml": _run(1, datetime.now(timezone.utc))})
        assert sl.stale_peers_for_probe("convergence-health.yml", gh_caller=gh) == []

    def test_success_leg_selector_routes_to_the_success_classifier(self) -> None:
        gh = _gh_caller(runs={LOOP: _run(1, NOW)}, success_runs={})
        git = _git_runner(sha="cafebabe", ts=0)
        assert sl.stale_peers_for_probe(LOOP, "success", peers=PEERS, now=NOW, gh_caller=gh, git_runner=git) == [LOOP]
