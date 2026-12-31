"""The posting step: the files it loads are the listed ones, and it posts only well-formed checks on the run's commit."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import app_token, github_client, run, verdict_poster
from tests.fixtures import loaded_files

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / "scripts/personas/posting_files.yaml"
HEAD, APP_ID = "a" * 40, 424242
RUNNER = "scripts/personas/run.py"


def test_the_posting_step_loads_only_the_listed_files(tmp_path: Path) -> None:
    listed = set(yaml.safe_load(LIST.read_text(encoding="utf-8"))["steps"]["post"])
    assert loaded_files.closure([RUNNER], ["scripts.personas." + run.VERBS["post"]]) == listed
    Path(tmp_path, "event.json").write_text(json.dumps({"workflow_run": {"head_sha": HEAD}}), encoding="utf-8")
    Path(tmp_path, "to-post.json").write_text(json.dumps({"app_id": None, "bodies": []}), encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "GITHUB_EVENT_PATH": str(tmp_path / "event.json"), "GITHUB_REPOSITORY": "o/r"}
    code, seen, said = loaded_files.watched(
        ROOT / RUNNER, ["post"], root=ROOT, cwd=tmp_path, env=env, report=tmp_path / "report.json"
    )
    assert code == 0 and seen <= listed, said


def _body(**over: Any) -> dict[str, Any]:
    body = {"name": "persona-verdict/plan_critic", "head_sha": HEAD, "conclusion": "success"}
    return {**body, "title": "t", "summary": "s", "text": None, **over}


GATE = _body(name="persona-verdict-gate", conclusion="failure", text="x")


def test_a_well_formed_file_passes_the_check() -> None:
    assert verdict_poster.checked({"app_id": APP_ID, "bodies": [_body(), GATE]}, HEAD) == (APP_ID, [_body(), GATE])


@pytest.mark.parametrize(
    "doc",
    [
        None,
        {"app_id": APP_ID, "bodies": {}},
        {"app_id": None, "bodies": [_body()]},
        {"app_id": True, "bodies": [_body()]},
        {"app_id": APP_ID, "bodies": [{**_body(), "status": "queued"}]},
        {"app_id": APP_ID, "bodies": [{k: v for k, v in _body().items() if k != "text"}]},
        {"app_id": APP_ID, "bodies": [_body(title=1)]},
        {"app_id": APP_ID, "bodies": [_body(text=1)]},
        {"app_id": APP_ID, "bodies": [_body(name="ci-status")]},
        {"app_id": APP_ID, "bodies": [_body(name="persona-verdict/")]},
        {"app_id": APP_ID, "bodies": [_body(conclusion="neutral")]},
        {"app_id": APP_ID, "bodies": [_body(head_sha="b" * 40)]},
        {"app_id": APP_ID, "bodies": [_body(), _body(title="again")]},
        {"app_id": APP_ID, "bodies": [_body(name=f"persona-verdict/r{n}") for n in range(41)]},
    ],
)
def test_any_other_file_is_refused_before_a_token_is_asked_for(
    doc: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "event.json"))
    monkeypatch.setattr(app_token, "session", lambda *a: pytest.fail("a token was asked for"))
    Path("event.json").write_text(json.dumps({"workflow_run": {"head_sha": HEAD}}))
    Path("to-post.json").write_text(json.dumps(doc))
    assert verdict_poster.main([]) == 1
    assert "PERSONA-VERDICT FAIL ValueError" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("run_fields", "head"),
    [
        ({"path": ".github/workflows/ci.yml", "head_sha": HEAD}, HEAD),
        (
            {
                "path": github_client.OVERRIDE_WORKFLOW,
                "head_sha": "b" * 40,
                "display_title": f"persona-verdict-override 7 {HEAD} plan_critic 3 " + "d" * 64,
            },
            HEAD,
        ),
        ({"path": github_client.OVERRIDE_WORKFLOW, "head_sha": HEAD, "display_title": "other"}, ""),
        ({}, ""),
    ],
    ids=["a-pull-request", "an-override", "an-override-without-its-title", "no-run"],
)
def test_the_commit_comes_from_the_runs_event(run_fields: dict[str, Any], head: str) -> None:
    assert verdict_poster.head_of({"workflow_run": run_fields}) == head
