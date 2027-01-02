"""The verdict chain finds main's files through the path resolver, and only in a project that was named (rec-5960)."""

from __future__ import annotations

import ast
import importlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from ontheloop.paths import ENV_VAR, contract_rel
from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.closing_list import document
from scripts.persona_contracts import findings, findings_read, load_index
from scripts.personas import closing_list_input, egress_control, plan_input, reference_hits, review_input, route, scout_input
from tests.fixtures.project_root import make_fixture_project

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = ("scripts/personas", "scripts/persona_contracts")
# Modules another rec moves: the floor and the control (rec-5962), the entry point (rec-6030).
LATER = {f"scripts/personas/{name}.py" for name in ("egress_floor_container", "egress_container_control", "run")}
# A persona's builder names its own contract in full, because validate_persona_contract_binding reads that name.
BINDINGS = {
    ("scripts/personas/closing_list_input.py", "docs/contracts/personas/closing_list_reviewer.yaml"),
    ("scripts/personas/plan_input.py", "docs/contracts/personas/plan_critic.yaml"),
    ("scripts/personas/review_input.py", "docs/contracts/personas/code_reviewer.yaml"),
    ("scripts/personas/scout_input.py", "docs/contracts/personas/decision_scout.yaml"),
}
# The network rules' role row is in this repository's own table, so the path stays written out (rec-8279).
EGRESS = {("scripts/personas/egress_control.py", "config/persona_verdict_egress.yaml")}
# This repository's own review rules in the code reviewer's input (rec-5585).
OWN_RULES = {
    ("scripts/personas/review_input.py", "tests/AGENTS.md"),
    ("scripts/personas/review_input.py", "terraform/personal"),
}


def _modules() -> dict[str, str]:
    found = {p.relative_to(ROOT).as_posix(): p for folder in FOLDERS for p in sorted((ROOT / folder).rglob("*.py"))}
    return {rel: path.read_text(encoding="utf-8") for rel, path in found.items() if rel not in LATER}


def test_trusted_base_refuses_marker_resolution(tmp_path: Path) -> None:
    """A verb started in another project's folder with no project named stops, and reads nothing there."""
    decoy = make_fixture_project(tmp_path)
    config = decoy / contract_rel("project-configuration.yaml")
    config.parent.mkdir(parents=True)
    row = {"id": "gates.verdict_app.app_id", "defaults": {"local": 424242, "cloud": 424242}}
    config.write_text(yaml.safe_dump({"settings": [row]}), encoding="utf-8")
    code = "import sys; sys.path[:0] = sys.argv[1:]; from scripts.personas import override; print(override.app_id())"
    argv = [sys.executable, "-c", code, str(ROOT), str(ROOT / "packages/ontheloop-py/src")]
    env = {k: v for k, v in os.environ.items() if k != ENV_VAR}

    def run(**extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(argv, cwd=decoy, env=env | extra, capture_output=True, text=True, encoding="utf-8", check=False)

    refused = run()
    assert refused.returncode != 0 and ENV_VAR in refused.stderr and "424242" not in refused.stdout
    assert run(**{ENV_VAR: str(decoy)}).stdout.strip() == "424242"


def test_no_module_finds_the_repository_from_its_own_location() -> None:
    sources = _modules()
    assert len(sources) > 70
    assert {rel: lines for rel, text in sources.items() if (lines := root_sites(text)[0])} == {}


def test_only_the_trusted_root_asks_for_the_active_project() -> None:
    """Any other call, or a role asked for without a project, would accept the one around the working directory.

    The tools that a session runs are the exceptions.
    """
    tools = {"local_run", "override_request", "terraform_review/cases", "terraform_review/trial"}
    allowed = {"scripts/personas/execute.py", *(f"scripts/personas/{name}.py" for name in tools)}
    needed = {"current": 1, "role": 2, "role_rel": 2}
    callers = {
        rel
        for rel, text in _modules().items()
        if rel.startswith("scripts/personas/")
        for node in ast.walk(ast.parse(text))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) < needed.get(node.func.id, 0)
    }
    assert callers == allowed


def test_the_paths_still_written_out_are_the_named_ones() -> None:
    table, rows, index = _repo_paths._load(ROOT)
    shipping = set(_repo_paths._modules(ROOT, index)) & set(_modules())
    left = set()
    for rel in shipping:
        sites = _repo_paths._counted(rel, _repo_paths.path_sites(_modules()[rel], index, table) or [], rows)
        left |= {(rel, site.literal) for site in sites if site.form == "path"}
    assert left == BINDINGS | EGRESS | OWN_RULES


def test_the_names_the_reviewers_see_are_unchanged() -> None:
    assert route.FIXTURE_DIR == "tests/fixtures/persona_verdict/fixture_pr/"
    assert route.PLANS == reference_hits.PLANS == "docs/plans/"
    assert route.CONFIG == "docs/contracts/project-configuration.yaml"
    assert egress_control.CONFIG == "config/persona_verdict_egress.yaml"
    assert (plan_input.PROJECT_CONTEXT, review_input.PROJECT_CONTEXT) == ("docs/PROJECT_CONTEXT.md",) * 2
    assert (plan_input.DECISIONS, scout_input.DECISIONS) == ("docs/DECISIONS.md",) * 2
    assert (plan_input.ROADMAP, scout_input.ROADMAP) == ("docs/ROADMAP-PLATFORM.yaml",) * 2
    assert (scout_input.INDEX, review_input.ARCHIVE) == ("docs/decisions-index.json", "docs/DECISIONS_ARCHIVE.md")


@pytest.mark.parametrize(
    "files",
    [
        [{"filename": "tests/fixtures/persona_verdict/fixture_pr_evil/a.txt", "status": "added"}],
        [{"filename": f"{route.FIXTURE_DIR}a.txt", "previous_filename": "scripts/a.py", "status": "renamed"}],
    ],
)
def test_a_diff_that_leaves_the_fixture_folder_is_no_fixture(files: list[dict[str, Any]]) -> None:
    assert route.fixture_paths(files, False) == []


def test_a_projects_personas_are_never_answered_for_another(tmp_path: Path) -> None:
    """restrict_result judges by the contracts of the root it is given, in one process and in either order."""
    other = make_fixture_project(tmp_path)
    index = yaml.safe_load((ROOT / contract_rel("executor-personas.yaml")).read_text(encoding="utf-8"))
    (other / contract_rel("personas")).mkdir(parents=True)
    (other / contract_rel("executor-personas.yaml")).write_text(yaml.safe_dump(index), encoding="utf-8")
    for row in index["personas"]:
        text = (ROOT / row["contract"]).read_text(encoding="utf-8")
        doc = yaml.safe_load(text)
        if row["persona"] == "code_reviewer":
            doc["output_schema"]["properties"]["verdict"]["enum"] = ["ONLY_HERE"]
        (other / row["contract"]).write_text(yaml.safe_dump(doc), encoding="utf-8")
    out = {"verdict": "ONLY_HERE", "findings": []}
    answers = [findings.restrict_result("code_reviewer", out, root) for root in (ROOT, other, ROOT)]
    assert answers == [None, out, None]


def test_persona_contracts_read_the_active_project(
    fixture_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = yaml.safe_load((ROOT / contract_rel("executor-personas.yaml")).read_text(encoding="utf-8"))
    index["personas"] = index["personas"][:1]
    path = fixture_project / contract_rel("executor-personas.yaml")
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(index), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert [row.persona for row in load_index().personas] == [index["personas"][0]["persona"]]
    problems = importlib.import_module("scripts.persona_contracts.render").check()
    assert len(problems) == 1 and "cannot render" in problems[0]
    seen: list[tuple[list[str], Path]] = []

    def git(argv: list[str], cwd: Path, **_: Any) -> subprocess.CompletedProcess[str]:
        seen.append((argv, cwd))
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(findings_read.subprocess, "run", git)
    with pytest.raises(findings_read.ReadError):
        findings_read.verdict_app_id()
    assert seen == [(["git", "show", "origin/main:docs/contracts/project-configuration.yaml"], fixture_project)]


def test_the_closing_list_input_reads_the_named_project_without_a_base_root(fixture_project: Path, tmp_path: Path) -> None:
    (fixture_project / "scripts").mkdir()
    (fixture_project / "scripts/widget.py").write_text("MAX_TRIES = 3\n", encoding="utf-8")
    row = {"id": "rec-10", "claim": "done", "priority": "Low", "title": "Retry", "file": "scripts/widget.py"}
    row |= {"context": "Retry it.", "acceptance": "grep -q MAX_TRIES scripts/widget.py"}
    head = tmp_path / "head"
    listed = head / document.folder() / "2027-01-04.yaml"
    listed.parent.mkdir(parents=True)
    listed.write_text(document.dump("2027-01-04", [row]), encoding="utf-8")
    assert "scripts/widget.py:1: MAX_TRIES = 3" in closing_list_input.build(head, {})["search_hits"]
