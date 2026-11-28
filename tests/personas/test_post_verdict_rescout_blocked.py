"""The re-scout required check of a blocked critic, and the fallback no-result marker scoped to outage routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import post_verdict

ROOT = Path(__file__).resolve().parents[2]
SHA = "e" * 40
SCOUT, CRITIC = "decision_scout", "plan_critic"
BLOCKED = {
    "route": CRITIC,
    "lane": "in_session",
    "reason": "scout_stale",
    "scout_fingerprint": "v1:" + "1" * 64,
    "head_fingerprint": "v1:" + "2" * 64,
}


def _prepare(tmp_path: Path, routes: list[str], blocked: list[Any], allowlisted: bool = True) -> Path:
    (tmp_path / "prepared").mkdir()
    resolution = {"resolved": True, "head_sha": SHA, "allowlisted": allowlisted, "number": 7}
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps(resolution))
    doc = {"routes": routes, "plan_paths": [], "fixture_paths": [], "carried": [], "rescout": {}, "rescout_blocked": blocked}
    (tmp_path / "prepared" / "routes.json").write_text(json.dumps(doc))
    (tmp_path / "results").mkdir()
    (tmp_path / "results-fallback").mkdir()
    return tmp_path


def _plan(work: Path) -> list[dict[str, Any]]:
    return post_verdict.plan_all(ROOT, work, "o/r", "t")


def test_rescout_blocked_posts_a_failure_titled_re_scout_required(tmp_path: Path) -> None:
    bodies = _plan(_prepare(tmp_path, [], [BLOCKED]))
    assert len(bodies) == 1
    body = bodies[0]
    assert body["name"] == f"persona-verdict/{CRITIC}" and body["head_sha"] == SHA
    assert body["conclusion"] == "failure" and body["title"] == post_verdict.RESCOUT_TITLE == "re-scout required"
    assert not body["title"].startswith("verdict ") and body["text"] is None
    assert "scout_stale" in body["summary"] and BLOCKED["head_fingerprint"] in body["summary"]


def test_non_allowlisted_author_gets_no_rescout_body(tmp_path: Path) -> None:
    assert _plan(_prepare(tmp_path, [], [BLOCKED], allowlisted=False)) == []
    work = tmp_path / "y"
    work.mkdir()
    assert _plan(_prepare(work, [], [{"route": "Bad Route"}, "junk"])) == []


def _fallback_titles(work: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("PERSONA_FALLBACK_RESULT", "success")
    return {b["name"].split("/")[1]: b["title"] for b in _plan(work)}


def test_partial_fallback_marks_only_outage_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work = _prepare(tmp_path, [SCOUT, CRITIC], [])
    (work / "results" / f"outage-{CRITIC}.json").write_text("{}")
    titles = _fallback_titles(work, monkeypatch)
    assert post_verdict.FALLBACK_NO_RESULT in titles[CRITIC]
    assert post_verdict.FALLBACK_NO_RESULT not in titles[SCOUT]


def test_drill_fallback_marks_every_route_without_a_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work = _prepare(tmp_path, [SCOUT, CRITIC], [])
    titles = _fallback_titles(work, monkeypatch)
    assert all(post_verdict.FALLBACK_NO_RESULT in t for t in titles.values())
    assert post_verdict.fallback_routes(work, [SCOUT, CRITIC]) == {SCOUT, CRITIC}
