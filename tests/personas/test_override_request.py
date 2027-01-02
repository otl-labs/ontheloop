"""The override's asking side: a plan critic REVISE is asked for, shown and cleared, and never without its own review."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import override, override_request, post_verdict, resolve_pr
from scripts.session import merge_checks
from src.common import ducklake_reader_client

ROOT = Path(__file__).resolve().parents[2]

REPO = "o/r"
HEAD = "a" * 40
APP = {"id": 424242}
CRITIC = "plan_critic"
CRITIC_OUT = {
    "outcome": "success",
    "verdict": "REVISE",
    "findings": [
        {"id": "10:context[red overlap]", "severity": "blocking", "title": "wrong"},
        {"id": "5c:scope[0]", "severity": "nit", "title": "small"},
    ],
}
REVIEW = {
    "id": "rec-41",
    "status": "open",
    "tags": ["ws-x", "critic-override"],
    "context": f"PR 7 at {HEAD[:8]}: wrong finding",
}
ASK = ["--repo", REPO, "--pr", "7", "--route", CRITIC, "--review", "rec-41"]


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict[str, Any]]:
    """The head's checks: the verdict job's own check for a plan critic REVISE, as check run 55."""
    monkeypatch.setenv("GITHUB_RUN_ID", "900")
    monkeypatch.setattr(post_verdict, "success_output", lambda *a: CRITIC_OUT)
    monkeypatch.setattr(override_request, "_recs", lambda rec_id: [REVIEW] if rec_id == "rec-41" else [])
    monkeypatch.setattr(override, "app_id", lambda *_: APP["id"])
    verdict, ids, out = post_verdict.overridable_output(tmp_path, CRITIC, {"route": CRITIC}) or ("", [], {})
    text = post_verdict.record_text(CRITIC, HEAD, verdict, ids, out)
    row = {"id": 55, "app": APP, "name": f"persona-verdict/{CRITIC}", "head_sha": HEAD, "status": "completed"}
    row |= {"conclusion": "failure", "output": {"title": f"verdict {verdict}", "text": text}}
    rows: list[dict[str, Any]] = [row]
    producer = {"path": override.VERDICT_WORKFLOW, "event": "workflow_run", "head_branch": "main"}
    answers = {
        "pulls/7": {"state": "open", "head": {"sha": HEAD, "repo": {"full_name": REPO}}},
        "check-runs/55": row,
        f"commits/{HEAD}/check-runs": {"check_runs": rows},
        "actions/runs/900": producer | {"display_title": f"persona-verdict pull_request {HEAD}"},
        f"actions/workflows/{override.OVERRIDE_FILE}/runs": {"workflow_runs": []},
    }
    monkeypatch.setattr(resolve_pr, "get_json", lambda path, token: answers[path.split("?")[0].removeprefix("/repos/o/r/")])
    return rows


def test_a_plan_critic_revise_is_asked_for_shown_and_cleared(
    held: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    fields = override_request.request(REPO, None, 7, CRITIC, "rec-41")
    assert fields == {
        "pr": "7",
        "head_sha": HEAD,
        "route": CRITIC,
        "check_run_id": "55",
        "ids_digest": override.ids_digest(["10:context[red overlap]"]),
        "review_rec": "rec-41",
    }
    assert override_request.main(ASK) == 0
    printed = capsys.readouterr().out
    assert "persona-verdict-override.yml/dispatches -f ref=main" in printed
    assert all(f"-f 'inputs[{key}]={value}'" in printed for key, value in fields.items())
    shown = "\n".join(override.render({"GITHUB_REPOSITORY": REPO, **{f"INPUT_{k.upper()}": v for k, v in fields.items()}}))
    assert "10:context[red overlap]: wrong" in shown and "5c:scope[0]" not in shown and "Why it is needed: rec-41" in shown
    approved = {**fields, "pr": 7, "check_run_id": 55, "run_id": 70, "approver": "op", "approved_at": "t", "url": "u"}
    body = post_verdict.plan_override({"override": approved}, REPO, None)
    after = {**held[0], "id": 56, "conclusion": body["conclusion"], "output": {"title": body["title"]}}
    assert (merge_checks.standing(held) or {})["id"] == 55
    assert (merge_checks.standing([*held, after]) or {})["id"] == 56 and body["conclusion"] == "success"


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"status": "closed"}, "not an open recommendation tagged critic-override"),
        ({"tags": ["persona"]}, "not an open recommendation tagged critic-override"),
        ({"tags": ["not-critic-override"]}, "not an open recommendation tagged critic-override"),
        ({"tags": "critic-override-later"}, "not an open recommendation tagged critic-override"),
        ({"tags": None}, "not an open recommendation tagged critic-override"),
        ({"context": f"PR 7 at {'b' * 8}: an earlier head"}, f"does not name commit {HEAD[:8]},"),
    ],
)
def test_no_override_is_asked_for_without_its_own_review(
    held: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: dict[str, str],
    reason: str,
) -> None:
    monkeypatch.setattr(override_request, "_recs", lambda rec_id: [REVIEW | change])
    assert override_request.main(ASK) == 1
    assert reason in capsys.readouterr().out
    monkeypatch.setattr(override_request, "_recs", lambda rec_id: [])
    assert override_request.main(ASK) == 1


@pytest.mark.parametrize("case", ["none", "passed", "cleared", "no-record"])
def test_a_request_refuses_a_head_with_nothing_to_override(
    held: list[dict[str, Any]], case: str, capsys: pytest.CaptureFixture[str]
) -> None:
    if case == "none":
        held.clear()
    elif case == "passed":
        held[0] |= {"conclusion": "success", "output": {"title": "verdict PROCEED", "text": "x"}}
    elif case == "cleared":
        held[0] |= {"conclusion": "success", "output": {**held[0]["output"], "title": "REVISE overridden by op"}}
    else:
        held[0]["output"]["text"] = "- 10:context[red overlap]: wrong"
    assert override_request.main(ASK) == 1
    assert "PERSONA-OVERRIDE refused: " in capsys.readouterr().out


def test_the_workflow_hands_render_each_field_a_request_holds(held: list[dict[str, Any]]) -> None:
    doc = yaml.safe_load((ROOT / override.OVERRIDE_WORKFLOW).read_text(encoding="utf-8"))
    step = next(s for s in doc["jobs"]["render"]["steps"] if s.get("id") == "override-render")
    fields = override_request.request(REPO, None, 7, CRITIC, "rec-41")
    handed = {key: value for key, value in step["env"].items() if key.startswith("INPUT_")}
    assert handed == {f"INPUT_{key.upper()}": f"${{{{ inputs.{key} }}}}" for key in fields}


def test_the_review_read_uses_the_shared_aws_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(ducklake_reader_client, "make_reader", lambda *a, **k: made.append((a, k)))
    monkeypatch.setattr(ducklake_reader_client, "fetch_recs_by_ids", lambda reader, ids: ([REVIEW], []))
    assert override_request._recs("rec-41") == [REVIEW]
    assert made == [((), {})]
