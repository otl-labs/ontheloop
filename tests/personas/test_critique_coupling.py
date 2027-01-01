"""The plan_critic re-scout coupling: the critic runs only after a matching non-BLOCK scout verdict."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import critique_coupling, rescout, route

ROOT = Path(__file__).resolve().parents[2]
PLAN_REL = "docs/plans/PLAN-sample.yaml"
RESOLUTION = {"change_id": "o/r#7", "head_sha": "a" * 40}
CRITIC, SCOUT = critique_coupling.CRITIC, critique_coupling.SCOUT


@pytest.fixture(autouse=True)
def _live_tree_reads_in_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """The in-session lane is the rollback path; the live row reads actions, so only the live root is pinned to it."""
    real = critique_coupling._lane
    monkeypatch.setattr(critique_coupling, "_lane", lambda root: critique_coupling.IN_SESSION if root == ROOT else real(root))


def _plan_text(rows: list[dict[str, Any]] | None, schema_version: int = 6) -> str:
    plan = yaml.safe_load((ROOT / "docs/plans/PLAN-plan-critic-add.yaml").read_text(encoding="utf-8"))
    plan["schema_version"] = schema_version
    plan["gate_rounds"] = rows or []
    return yaml.safe_dump(plan, sort_keys=False)


def _head_fp(text: str) -> str:
    return rescout.fingerprints({PLAN_REL: {"plan": text, "sidecar": None}}, ROOT, [])[PLAN_REL]


def _row(fp: str, verdict: str = "NO_FLAGS") -> dict[str, Any]:
    return {"gate": "decision-scout", "round": 1, "verdict": verdict, "scout_input_fingerprint": fp}


def _decide(text: str, routes: list[str] | None = None) -> tuple[list[str], list[dict[str, str]]]:
    doc = {"routes": routes or [SCOUT, CRITIC], "plan_paths": [PLAN_REL], "carried": []}
    inputs = {PLAN_REL: {"plan": text, "sidecar": None}}
    return critique_coupling.decide(doc, RESOLUTION, inputs, ROOT, "o/r", None)


def _with_fp(verdict: str = "NO_FLAGS") -> tuple[str, str]:
    fp = _head_fp(_plan_text(None))
    return _plan_text([_row(fp, verdict)]), fp


def test_in_session_row_matching_head_keeps_the_critic() -> None:
    text, _fp = _with_fp()
    routes, blocked = _decide(text)
    assert routes == [SCOUT, CRITIC] and blocked == []


def test_in_session_ready_after_draft_scout_keeps_the_critic() -> None:
    # a scout row recorded while the PR was a draft still matches the same scout inputs once it is ready
    text, fp = _with_fp()
    again, _ = _with_fp("FLAGS_FOUND")
    assert _head_fp(again) == fp
    assert _decide(text)[1] == [] and _decide(again)[1] == []


def test_in_session_stale_or_missing_row_blocks_the_critic() -> None:
    routes, blocked = _decide(_plan_text(None))
    assert routes == [SCOUT] and [b["reason"] for b in blocked] == ["no_scout"]
    assert blocked[0]["lane"] == "in_session" and blocked[0]["route"] == CRITIC and blocked[0]["head_fingerprint"]
    routes, blocked = _decide(_plan_text([_row("v1:" + "0" * 64)]))
    assert routes == [SCOUT] and blocked[0]["reason"] == "scout_stale"
    assert blocked[0]["scout_fingerprint"] == "v1:" + "0" * 64


def test_in_session_block_row_blocks_the_critic() -> None:
    text, fp = _with_fp("BLOCK")
    routes, blocked = _decide(text)
    assert routes == [SCOUT] and blocked[0]["reason"] == "scout_block" and blocked[0]["scout_fingerprint"] == fp


def _actions_root(tmp_path: Path) -> Path:
    src = (ROOT / route.CONFIG).read_text(encoding="utf-8")
    data = yaml.safe_load(src)
    for row in data["settings"]:
        if row.get("id") == "gates.decision_scout.verdict_source":
            row["defaults"] = {"local": "actions", "cloud": "actions"}
    target = tmp_path / route.CONFIG
    target.parent.mkdir(parents=True)
    target.write_text(yaml.safe_dump(data), encoding="utf-8")
    return tmp_path


def _actions(tmp_path: Path, routes: list[str], carried: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, str]]]:
    doc = {"routes": routes, "plan_paths": [PLAN_REL], "carried": carried}
    return critique_coupling.decide(doc, RESOLUTION, None, _actions_root(tmp_path), "o/r", None)


def test_actions_lane_keeps_only_a_carried_non_block_scout(tmp_path: Path) -> None:
    carried = [{"route": SCOUT, "verdict": "NO_FLAGS", "fingerprints": {PLAN_REL: "v1:" + "1" * 64}}]
    assert _actions(tmp_path, [CRITIC], carried) == ([CRITIC], [])
    routes, blocked = _actions(tmp_path / "b", [CRITIC], [{**carried[0], "verdict": "BLOCK"}])
    assert routes == [] and blocked[0]["reason"] == "scout_block" and blocked[0]["lane"] == "actions"
    assert blocked[0]["scout_fingerprint"] == "v1:" + "1" * 64


def test_actions_lane_blocks_when_the_scout_routes(tmp_path: Path) -> None:
    carried = [{"route": SCOUT, "verdict": "NO_FLAGS", "fingerprints": {}}]
    routes, blocked = _actions(tmp_path, [SCOUT, CRITIC], carried)
    assert routes == [SCOUT] and blocked[0]["reason"] == "scout_routed"


def test_actions_lane_blocks_a_same_head_or_disabled_scout(tmp_path: Path) -> None:
    routes, blocked = _actions(tmp_path, [CRITIC], [])
    assert routes == [] and blocked[0]["reason"] == "no_scout"


def test_unreadable_input_blocks(tmp_path: Path) -> None:
    routes, blocked = _decide("not: [a plan")
    assert routes == [SCOUT] and blocked[0]["reason"] == "unreadable"
    old = _plan_text(None, schema_version=5)
    assert _decide(old)[1][0]["reason"] == "unreadable"
    doc = {"routes": [CRITIC], "plan_paths": [PLAN_REL, "docs/plans/PLAN-other.yaml"], "carried": []}
    routes, blocked = critique_coupling.decide(doc, RESOLUTION, {}, ROOT, "o/r", None)
    assert routes == [] and blocked[0]["reason"] == "unreadable"
    empty = tmp_path / "empty"
    routes, blocked = critique_coupling.decide(
        {"routes": [CRITIC], "plan_paths": [PLAN_REL]}, RESOLUTION, {}, empty, "o/r", None
    )
    assert routes == [] and blocked[0]["lane"] == "unknown"


def test_coupling_ignores_heads_without_the_critic() -> None:
    for routes in ([], [SCOUT]):
        doc = {"routes": routes, "plan_paths": [PLAN_REL], "carried": []}
        assert critique_coupling.decide(doc, RESOLUTION, {}, ROOT, "o/r", None) == (routes, [])


def test_missing_inputs_are_fetched_at_the_head(monkeypatch: pytest.MonkeyPatch) -> None:
    text, _fp = _with_fp()
    calls: list[tuple[Any, ...]] = []

    def fetch(repo: str, token: str | None, head: str, paths: list[str]) -> dict[str, dict[str, str | None]]:
        calls.append((repo, token, head, paths))
        return {PLAN_REL: {"plan": text, "sidecar": None}}

    monkeypatch.setattr(rescout, "head_inputs", fetch)
    doc = {"routes": [SCOUT, CRITIC], "plan_paths": [PLAN_REL], "carried": []}
    routes, blocked = critique_coupling.decide(doc, RESOLUTION, None, ROOT, "o/r", "tok")
    assert routes == [SCOUT, CRITIC] and blocked == []
    assert calls == [("o/r", "tok", RESOLUTION["head_sha"], [PLAN_REL])]

    def broken(*_a: Any) -> Any:
        raise rescout.Unreadable("gone")

    monkeypatch.setattr(rescout, "head_inputs", broken)
    routes, blocked = critique_coupling.decide(doc, RESOLUTION, None, ROOT, "o/r", "tok")
    assert routes == [SCOUT] and blocked[0]["reason"] == "unreadable"
