"""The posting step: the files it loads are the listed ones, and it posts only well-formed checks on the run's commit."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import app_token, github_client, run, verdict_poster

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / "scripts/personas/posting_files.yaml"
HEAD, APP_ID = "a" * 40, 424242
RUNNER = "scripts/personas/run.py"
LOADED = """
import json, runpy, sys
opened = []
sys.addaudithook(lambda name, args: opened.append(str(args[0])) if name == "open" else None)
sys.argv = ["run.py", {verb!r}]
try:
    runpy.run_path({runner!r}, run_name="__main__")
except SystemExit as done:
    code = done.code
files = [str(m.__file__) for m in sys.modules.values() if getattr(m, "__file__", None)]
print(json.dumps([code, opened + files]))
"""


def _listed(verb: str) -> set[str]:
    return set(yaml.safe_load(LIST.read_text(encoding="utf-8"))["steps"][verb])


def _module_files(name: str) -> set[str]:
    """The repository files importing the dotted name loads: each package's __init__ and the module; none for a library."""
    parts, found = name.split("."), set()
    for depth in range(1, len(parts) + 1):
        base = Path(*parts[:depth])
        for rel in (base / "__init__.py", base.with_suffix(".py")):
            if (ROOT / rel).is_file():
                found.add(rel.as_posix())
    return found


def _imports(rel: str) -> set[str]:
    """Every module a file names in an import, at any depth of its code."""
    names: set[str] = set()
    for node in ast.walk(ast.parse((ROOT / rel).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
    return names


def _closure(module: str) -> set[str]:
    seen: set[str] = set()
    todo = _module_files(module) | {RUNNER}
    while todo:
        rel = todo.pop()
        seen.add(rel)
        todo |= set().union(*(_module_files(name) for name in _imports(rel))) - seen
    return seen


def _loaded(verb: str, folder: Path) -> set[str]:
    """The repository files a real run of the verb opens or imports, caches left out."""
    (folder / "event.json").write_text(json.dumps({"workflow_run": {"head_sha": HEAD}}), encoding="utf-8")
    (folder / "to-post.json").write_text(json.dumps({"app_id": None, "bodies": []}), encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "GITHUB_EVENT_PATH": str(folder / "event.json"), "GITHUB_REPOSITORY": "o/r"}
    code = LOADED.format(verb=verb, runner=str(ROOT / RUNNER))
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code], cwd=folder, env=env, capture_output=True, text=True, timeout=60, check=False
    )
    exit_code, files = json.loads(done.stdout.splitlines()[-1])
    assert exit_code == 0, done.stdout + done.stderr
    ours = {Path(f).resolve() for f in files if f.startswith(str(ROOT)) and "__pycache__" not in f}
    return {f.relative_to(ROOT).as_posix() for f in ours if f.is_file() and ".venv" not in f.parts}


def test_the_posting_step_loads_only_the_listed_files(tmp_path: Path) -> None:
    listed = _listed("post")
    assert _closure("scripts.personas." + run.VERBS["post"]) == listed
    assert _loaded("post", tmp_path) <= listed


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
