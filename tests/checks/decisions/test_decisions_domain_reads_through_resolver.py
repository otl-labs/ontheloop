"""The shipping decisions checks read through the path resolver (rec-6022, PLAN-decisions-checks-onto-resolver)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts import decisions_md
from scripts.checks.decisions import _baseline, consolidation, decisions_size_measure, validate_decision_currency
from scripts.checks.decisions.validate_supersession_annotations import validate_supersession_annotations
from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.paths import role_rel, use_project
from tests.fixtures.project_root import make_fixture_project

REPO = Path(__file__).resolve().parents[3]
DOMAIN = "scripts/checks/decisions/"
SKILL = ".claude/skills/decision-scout/SKILL.md"
HEALTHY = "`superseded_compacted` demotes. `superseded_pointer` is NEVER filtered and NEVER severity-reduced.\n"


def _shipped(table: object) -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", DOMAIN], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    )
    modules = [p for p in done.stdout.split() if p.endswith(".py") and "/" not in p[len(DOMAIN) :]]
    return [m for m in modules if _repo_paths._shipping_module(table, m)]


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_decisions_domain_holds_zero_sites() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    table, rows, index = loaded
    shipped = _shipped(table)
    assert shipped
    for module in shipped:
        text = (REPO / module).read_text(encoding="utf-8")
        sites = _repo_paths.path_sites(text, index, table) or []
        assert [(s.line, s.literal) for s in _repo_paths._gated(module, sites, rows)] == [], module
        assert root_sites(text)[0] == [], module


def test_decision_names_are_byte_identical() -> None:
    assert _baseline.decision_rels is decisions_md.decision_rels
    assert _baseline.decision_rels() == ("docs/DECISIONS.md", "docs/DECISIONS_ARCHIVE.md")
    assert role_rel("decisions_index") == "docs/decisions-index.json"
    assert role_rel("decision_options_exemptions") == "ontheloop/decisions/options_exemptions.yaml"
    assert role_rel("decision_supersession_waivers") == "ontheloop/decisions/supersession_waivers.yaml"
    assert role_rel("decision_migration_consolidations") == "docs/decision-migration/consolidations/"
    assert consolidation.CONTRACT == "docs/contracts/decision-compaction.yaml"
    assert decisions_size_measure.CONTRACT == "docs/contracts/decision-entry.yaml"


def test_decisions_checks_follow_active_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_fixture_project(tmp_path)
    _write(
        project,
        "docs/DECISIONS.md",
        "## Decision 9001: Alpha (Decided)\n\n**Status:** Decided\n\n**Decision:** Supersedes Decision 9000.\n\n---\n",
    )
    _write(project, "docs/DECISIONS_ARCHIVE.md", "")
    _write(project, "ontheloop/decisions/supersession_waivers.yaml", "waivers: []\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    failed: list[str] = []
    with use_project(project):
        validate_supersession_annotations(failed)
    assert failed
    assert "Decision 9001 supersedes/amends Decision 9000" in capsys.readouterr().out


def test_skill_read_falls_back_to_release_copy(tmp_path: Path) -> None:
    tree, release = tmp_path / "tree", tmp_path / "release"
    tree.mkdir()

    def run() -> list[str]:
        failed: list[str] = []
        validate_decision_currency._check_i5(tree, failed, release)
        return failed

    assert any("not found" in f and str(tree) in f and str(release) in f for f in run())
    _write(release, SKILL, "no clauses\n")
    assert any("I5" in f and "missing" in f for f in run())
    _write(release, SKILL, HEALTHY)
    assert run() == []
    _write(tree, SKILL, json.dumps("whose status is active"))
    assert any("retired" in f for f in run())
