"""plan_critic routing once implemented: draft and ready plan PRs, the keyed pair, and rescout_blocked."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import rescout, resolve_pr, route

ROOT = Path(__file__).resolve().parents[2]
SCOUT, CRITIC = "decision_scout", "plan_critic"
PLAN = "docs/plans/PLAN-x.yaml"


def _files() -> list[dict[str, Any]]:
    return [{"filename": PLAN, "status": "added"}]


def _route(draft: bool) -> list[str]:
    return route.route(_files(), False, draft, "o/r", "head", "base", "t", ROOT)


def test_plan_critic_routes_on_ready_plan_pr_once_implemented() -> None:
    assert CRITIC in route.bound_personas(ROOT)
    assert _route(False) == [SCOUT, CRITIC]


def test_plan_critic_routes_on_a_draft_plan_pr() -> None:
    assert _route(True) == [SCOUT, CRITIC]


def test_is_keyed_accepts_the_scout_then_critic_pair_only() -> None:
    assert route.is_keyed([SCOUT, CRITIC], "trigger", ROOT)
    assert route.is_keyed([CRITIC], "trigger", ROOT)
    assert not route.is_keyed([CRITIC, SCOUT], "trigger", ROOT)
    assert not route.is_keyed([SCOUT, CRITIC], "ci", ROOT)
    assert not route.is_keyed([SCOUT, CRITIC], None, ROOT)
    assert not route.is_keyed([SCOUT, CRITIC, "canary_persona"], "trigger", ROOT)
    assert not route.is_keyed([CRITIC, "canary_persona"], "trigger", ROOT)


def test_rescout_blocked_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prepared").mkdir()
    resolution = {"resolved": True, "head_sha": "h", "base_ref": "main", "draft": False}
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps(resolution))
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"workflow_run": {"path": route.TRIGGER_PATH, "conclusion": "success"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("OTL_PROJECT_ROOT", str(ROOT))  # run.py main() pins it before it calls the verb
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setattr(route, "changed_files", lambda *a: (_files(), False, "m"))
    monkeypatch.setattr(route, "filter_upstream", lambda up, concl, routes, *a: (routes, True))
    decision = rescout.Decision(routes=[CRITIC], carried=[], rescout={}, inputs=None)
    monkeypatch.setattr(rescout, "decide", lambda *a: decision)
    blocked = {"route": CRITIC, "lane": "in_session", "reason": "no_scout", "scout_fingerprint": "", "head_fingerprint": "f"}
    monkeypatch.setattr(route.critique_coupling, "decide", lambda *a: ([], [blocked]))
    monkeypatch.setattr(resolve_pr, "write_output", lambda **kw: None)
    assert route.main([]) == 0
    doc = json.loads((tmp_path / "prepared" / "routes.json").read_text())
    assert doc["routes"] == [] and doc["rescout_blocked"] == [blocked]
