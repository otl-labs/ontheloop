"""The plan_critic carry: only a standing PROCEED with equal critic inputs is carried; everything else runs."""

from __future__ import annotations

import json
import re
import shutil
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import (
    critique_coupling,
    gate_check,
    github_client,
    override,
    plan_critic_carry,
    plan_input,
    post_verdict,
    rescout,
    resolve_pr,
    route,
)
from scripts.roadmap import plan_fingerprint

ROOT = Path(__file__).resolve().parents[2]
CRITIC = critique_coupling.CRITIC
PLAN = "docs/plans/PLAN-persona-verdict-scout-carry.yaml"
SCOPED = "scripts/personas/rescout.py"
A, B, C = "a" * 40, "b" * 40, "c" * 40
APP_ID = 424242
RES = {"resolved": True, "allowlisted": True, "head_sha": B, "number": 7}
BASE: dict[str, Any] = yaml.safe_load((ROOT / PLAN).read_text(encoding="utf-8"))


def _plan(**over: Any) -> str:
    return yaml.safe_dump({**BASE, **over}, sort_keys=False)


def _row(gate: str, **more: Any) -> dict[str, Any]:
    return {"gate": gate, "round": 9, "verdict": "PROCEED", **more}


@pytest.fixture
def main(tmp_path: Path) -> Path:
    context = (plan_input.PROJECT_CONTEXT, plan_input.DEPLOY_PATHS, plan_input.DECISION_ENTRY, plan_input.DECISION_KIND)
    for rel in (*plan_fingerprint.tree_files(), *context, "config/persona_image.yaml", *(r["file"] for r in BASE["scope"])):
        if (ROOT / rel).is_file():
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


class Api:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.commits = [A, B]
        self.checks: dict[str, list[dict[str, Any]]] = {}
        self.fail = ""
        monkeypatch.setattr(resolve_pr, "request", self.request)
        monkeypatch.setattr(github_client, "request", self.request)
        monkeypatch.setattr(override, "app_id", lambda: APP_ID)

    def request(self, method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        url = urllib.parse.unquote(url)
        if self.fail and self.fail in url:
            return 500, b"{}"
        if "/pulls/7/commits" in url:
            return 200, json.dumps([{"sha": s} for s in self.commits] if "&page=1" in url else []).encode()
        runs = self.checks.get(url.split("/commits/")[1].split("/")[0], [])
        assert "filter=all" in url
        return 200, json.dumps({"total_count": len(runs), "check_runs": runs}).encode()


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    return Api(monkeypatch)


def _inputs(text: str, sidecar: str | None = None) -> dict[str, dict[str, str | None]]:
    return {PLAN: {"plan": text, "sidecar": sidecar}}


def _check(main: Path, verdict: str = "PROCEED", head: str = A, back: str | None = None, **over: Any) -> dict[str, Any]:
    text = rescout.render_input(CRITIC, head, verdict, [], plan_critic_carry.keys(_inputs(_plan()), main), "9", back)
    ok = verdict == "PROCEED"
    run = {"id": 5, "name": f"persona-verdict/{CRITIC}", "app": {"id": APP_ID}, "status": "completed"}
    run |= {"conclusion": "success" if ok else "failure", "started_at": "2026-12-22T10:00:00Z"}
    return {**run, "output": {"title": f"verdict {verdict}", "text": text}, **over}


def _decide(main: Path, text: str, sidecar: str | None = None, res: dict[str, Any] | None = None) -> Any:
    return plan_critic_carry.decide([CRITIC], [PLAN], res or RES, _inputs(text, sidecar), main, "o/r", "t")


def test_gate_rounds_only_push_carries_the_plan_critic_verdict(main: Path, api: Api) -> None:
    api.checks[A] = [_check(main)]
    rounds = [*(BASE.get("gate_rounds") or []), _row("plan-critique", findings=[])]
    for text in (_plan(gate_rounds=rounds), _plan()):
        routes, carried, keys = _decide(main, text)
        assert routes == [] and carried[0]["from_head"] == A and carried[0]["verdict"] == "PROCEED"
        assert carried[0]["fingerprints"] == keys
    body = post_verdict._carried_body(ROOT, RES, carried[0], "o/r", "t")
    assert body["conclusion"] == "success" and body["title"] == f"verdict PROCEED (carried from {A[:7]})"
    rec = rescout.parse_input(body["text"])
    assert rec and rec["route"] == CRITIC and rec["head_sha"] == B and rec["carried_from"] == A


@pytest.mark.parametrize("change", ["purpose", "context", "wording-check", "kind-blind", "decision-scout", "sidecar"])
def test_a_changed_plan_or_sidecar_runs_the_critic(main: Path, api: Api, change: str) -> None:
    api.checks[A] = [_check(main)]
    text, sidecar = _plan(), None
    if change == "purpose":
        text = _plan(scope=[{**BASE["scope"][0], "purpose": "other"}, *BASE["scope"][1:]])
    elif change == "context":
        text = _plan(context=[*BASE["context"], "one more line"])
    elif change == "sidecar":
        sidecar = (ROOT / "docs/plans/approved/merge-gate-awaits-persona-runs.yaml").read_text(encoding="utf-8")
    else:
        text = _plan(gate_rounds=[*(BASE.get("gate_rounds") or []), _row(change)])
    assert _decide(main, text, sidecar)[:2] == ([CRITIC], [])


@pytest.mark.parametrize(
    "rel", [SCOPED, "docs/contracts/north-star.yaml", plan_input.PROJECT_CONTEXT, "config/persona_image.yaml"]
)
def test_a_changed_input_on_main_runs_the_critic(main: Path, api: Api, rel: str) -> None:
    api.checks[A] = [_check(main)]
    text = (main / rel).read_text(encoding="utf-8")
    pinned = re.sub(r"(?m)^digest: .*$", f'digest: "sha256:{"0" * 64}"', text)
    changed = pinned if "image" in rel else text + "\n# changed\n"
    assert changed != text
    (main / rel).write_text(changed, encoding="utf-8")
    assert _decide(main, _plan())[:2] == ([CRITIC], [])


def test_a_scope_row_that_is_a_directory_on_main_runs_the_critic(main: Path, api: Api) -> None:
    api.checks[A] = [_check(main)]
    (main / SCOPED).unlink()
    (main / SCOPED).mkdir()
    with pytest.raises(rescout.Unreadable):
        plan_critic_carry.keys(_inputs(_plan()), main)
    assert _decide(main, _plan())[:2] == ([CRITIC], [])


def test_only_a_standing_proceed_is_carried(main: Path, api: Api) -> None:
    late = "2026-12-22T11:00:00Z"
    runs: dict[str, list[dict[str, Any]]] = {
        "revise": [_check(main, "REVISE")],
        "revise then a passing re-run": [_check(main, "REVISE"), _check(main, id=6, started_at=late)],
        "overridden revise": [_check(main, "REVISE", conclusion="success")],
        "no result after": [
            _check(main),
            _check(main, id=6, started_at=late, conclusion="failure", output={"title": "no result"}),
        ],
        "another app": [_check(main, app={"id": 1})],
        "another head's record": [_check(main, head=C)],
        "no record": [_check(main, output={"title": "verdict PROCEED"})],
        "none": [],
    }
    for name, listed in runs.items():
        api.checks = {A: listed}
        assert _decide(main, _plan())[:2] == ([CRITIC], []), name


def test_the_newest_judged_head_decides_and_a_chain_names_the_judged_head(main: Path, api: Api) -> None:
    api.commits = [C, A, B]
    api.checks = {C: [_check(main, head=C)], A: [_check(main, "REVISE")]}
    assert _decide(main, _plan())[:2] == ([CRITIC], [])
    api.checks[A] = [_check(main, back=C)]
    assert _decide(main, _plan())[1][0]["from_head"] == C
    api.checks[A] = []
    assert _decide(main, _plan())[1][0]["from_head"] == C


def test_every_fault_runs_the_critic(main: Path, api: Api) -> None:
    api.checks[A] = [_check(main)]
    for marker in ("/check-runs", "/pulls/7/commits"):
        api.fail = marker
        assert _decide(main, _plan())[:2] == ([CRITIC], [])
    api.fail = ""
    api.commits = [B, A]
    assert _decide(main, _plan())[:2] == ([CRITIC], [])
    api.commits = [A, B]
    assert _decide(main, _plan(), res={**RES, "allowlisted": False})[0] == [CRITIC]
    assert _decide(main, "not: [a plan")[:2] == ([CRITIC], [])
    assert plan_critic_carry.decide([], [PLAN], RES, None, main, "o/r", "t") == ([], [], None)


def test_a_fresh_critic_check_records_the_keys_prepare_computed() -> None:
    doc = {"critic_keys": {PLAN: "v1:" + "0" * 64}}
    line = plan_critic_carry.fresh_input(doc, CRITIC, B, {"verdict": "PROCEED"}, "9")
    rec = rescout.parse_input(line)
    assert rec and rec["fingerprints"] == doc["critic_keys"] and rec["carried_from"] is None
    assert plan_critic_carry.fresh_input({}, CRITIC, B, {"verdict": "PROCEED"}, "9") is None
    assert plan_critic_carry.fresh_input(doc, "decision_scout", B, {"verdict": "NO_FLAGS"}, "9") is None


def test_route_main_runs_no_persona_for_a_carried_critic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prepared").mkdir()
    res = {"resolved": True, "allowlisted": True, "head_sha": B, "base_ref": "main", "draft": False, "number": 7}
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps(res))
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"workflow_run": {"path": route.TRIGGER_PATH, "conclusion": "success"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("OTL_PROJECT_ROOT", str(ROOT))  # run.py main() pins it before it calls the verb
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    monkeypatch.setattr(route, "changed_files", lambda *a: ([{"filename": PLAN, "status": "added"}], False, "m"))
    monkeypatch.setattr(route, "filter_upstream", lambda up, concl, routes, *a: (routes, True))
    monkeypatch.setattr(rescout, "decide", lambda *a: rescout.Decision(routes=[CRITIC], inputs={}))
    monkeypatch.setattr(route.critique_coupling, "decide", lambda doc, *a: (doc["routes"], []))
    entry = {"route": CRITIC, "verdict": "PROCEED"}
    monkeypatch.setattr(route.plan_critic_carry, "decide", lambda *a: ([], [entry], {PLAN: "k"}))
    written: dict[str, str] = {}
    monkeypatch.setattr(resolve_pr, "write_output", lambda **kw: written.update(kw))
    assert route.main([]) == 0
    doc = json.loads((tmp_path / "prepared" / "routes.json").read_text())
    assert doc["routes"] == [] and doc["carried"] == [entry] and doc["critic_keys"] == {PLAN: "k"}
    assert written["routes"] == "0" and written["keyed"] == "false"


def test_a_carried_title_never_releases_a_standing_revise(main: Path) -> None:
    title = f"verdict PROCEED (carried from {A[:7]})"
    carry = _check(main, id=6, started_at="2026-12-22T11:00:00Z", output={"title": title})
    held = _check(main, "REVISE")
    assert plan_critic_carry.merge_checks.standing([held, carry]) is held


def test_the_gate_check_concludes_on_a_carried_head(
    tmp_path: Path, main: Path, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.checks[A] = [_check(main)]
    body = post_verdict._carried_body(ROOT, RES, _decide(main, _plan())[1][0], "o/r", "t")
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    (work / "prepared" / "resolution.json").write_text(json.dumps(RES))
    gate = {"routes": [CRITIC], "changed": []}
    monkeypatch.setattr(gate_check.merge_checks, "verdict_app_id", lambda text: APP_ID)
    (work / "prepared" / gate_check.GATE_FILE).write_text(json.dumps(gate))
    assert gate_check.planned(work, "o/r", "t", []) is None
    out = gate_check.planned(work, "o/r", "t", [body])
    assert out is not None and out["head_sha"] == B and out["conclusion"] == "success"


def test_a_posted_fresh_critic_check_carries_prepares_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    keys = {PLAN: "v1:" + "0" * 64}
    (tmp_path / "prepared").mkdir()
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps(RES))
    doc = {"routes": [CRITIC], "carried": [], "rescout_blocked": [], "critic_keys": keys}
    (tmp_path / "prepared" / "routes.json").write_text(json.dumps(doc))
    monkeypatch.setattr(post_verdict, "success_output", lambda *a: {"verdict": "PROCEED"})
    body = post_verdict.plan_all(ROOT, tmp_path, "o/r", "t")[0]
    rec = rescout.parse_input(body["text"])
    assert rec and rec["route"] == CRITIC and rec["head_sha"] == B and rec["fingerprints"] == keys
