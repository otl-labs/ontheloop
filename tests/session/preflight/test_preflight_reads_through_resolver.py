"""The preflight finds the project through the path resolver (rec-5953)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from scripts import paths
from scripts.checks.hygiene._repo_paths import gated_counter
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.decisions_md import decision_rels
from scripts.preflight import (
    _common,
    _repository_predicates,
    awaiting_proof,
    context_docs,
    corpus_measures,
    decision_conditions,
    emergent_north_star,
    prose_context,
)
from tests.fixtures.session_preflight_module import preflight as _preflight

_CHECKOUT = Path(__file__).resolve().parents[3]
_DELETED = (
    "ROOT",
    "TERRAFORM_DIR",
    "ROADMAP_FILE",
    "ROADMAP_PLATFORM_PATH",
    "DECISIONS_FILE",
    "PRIORITY_QUEUE_FILE",
)


def _project() -> Path:
    return paths.current().project_root


def _plant(target: Path, text: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def test_preflight_holds_zero_sites() -> None:
    gated_of = gated_counter(_CHECKOUT, "HEAD")
    planted = 'TARGET = "docs/DECISIONS.md"\n'
    assert gated_of("scripts/preflight/prose_context.py", planted, "head"), "the gated counter is not live"
    listed = subprocess.run(
        ["git", "ls-files", "scripts/preflight/*.py", "scripts/session/preflight.py"],
        cwd=_CHECKOUT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert "scripts/session/preflight.py" in listed
    found = {}
    for rel in listed:
        text = (_CHECKOUT / rel).read_text(encoding="utf-8")
        roots, gated = root_sites(text)[0], gated_of(rel, text, "head")
        if roots or gated:
            found[rel] = (roots, gated)
    assert found == {}


def test_deleted_root_constants_absent() -> None:
    for name in _DELETED:
        assert not hasattr(_common, name), name
        assert not hasattr(_preflight, name), name
    assert not hasattr(_preflight, "PREFLIGHT_REPORT")


def test_report_path_follows_project_root(tmp_path: Path, monkeypatch) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert _preflight.report_path() == _project() / "ontheloop" / ".local" / "logs" / ".preflight-report.json"


def test_report_path_under_runtime_root() -> None:
    old = _plant(_project() / "logs" / ".preflight-report.json", '{"stale": true}')
    written = _preflight.write_report({"fresh": True})
    assert written == _preflight.report_path() == paths.current().runtime_root / "logs" / ".preflight-report.json"
    assert json.loads(written.read_text(encoding="utf-8")) == {"fresh": True}
    assert not old.exists()


def test_context_docs_reads_fixture_project(tmp_path: Path, monkeypatch) -> None:
    _plant(paths.role("roadmap"), "## Phase 9.9: Fixture only\n")
    _plant(paths.role("decisions"), "## Decision 1: Fixture (Open)\n## Decision 2: Other (Decided)\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    result = context_docs.read_context_files()
    assert result["roadmap_phase"] == "Phase 9.9: Fixture only"
    assert result["open_decisions_count"] == 1


def test_prose_context_measures_fixture_project() -> None:
    _plant(_project() / "CLAUDE.md", "fixture\n")
    _plant(paths.role("project_context"), "fixture context\n")
    report = prose_context.measure_prose_context()
    assert report["S1"]["files"] == [{"path": "CLAUDE.md", "prose_bytes": 8}]
    assert report["S8"]["files"] == [{"path": "docs/PROJECT_CONTEXT.md", "prose_bytes": 16}]


def test_awaiting_proof_reads_fixture_project(tmp_path: Path, monkeypatch) -> None:
    _plant(paths.role("plans") / "PLAN-fixture-only.yaml", "implementation_declared: true\nafter_merge_due_days: [\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    bucket = awaiting_proof.preflight_bucket()
    assert [p["slug"] for p in bucket["plans"]] == ["fixture-only"]
    assert bucket["plans"][0]["error"].startswith("plan unreadable")


def test_report_path_outside_any_project_fails_loudly(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "OTL_PROJECT_ROOT"} | {"PYTHONPATH": str(_CHECKOUT)}
    code = "from scripts.session.preflight import report_path; report_path()"
    run = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8")
    assert run.returncode != 0
    assert "ProjectRootNotFound" in run.stderr


def test_preflight_cwd_defaults_follow_project_root(tmp_path: Path, monkeypatch) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    planted = {"decisions_index": '{"decisions": []}', "port_build_status": "coupling_findings: [{status: open}]\n"}
    for name, text in planted.items():
        _plant(paths.role(name), text)
    for name in ("roadmap", "roadmap_archive"):
        shutil.copyfile(_CHECKOUT / paths.role_rel(name), _plant(paths.role(name), ""))
    for rel in decision_rels():
        _plant(_project() / rel, "")
    assert corpus_measures.index_bytes() == len(planted["decisions_index"])
    assert _repository_predicates.decision_index_bytes_exceed(1) is True
    assert _repository_predicates.roadmap_items_complete(["T4.22"]) is False
    assert decision_conditions.ports_open_coupling_findings_exceed(0) is True
    assert emergent_north_star.load_entries() == []
    asked: list[Path] = []
    monkeypatch.setattr(corpus_measures, "_git", lambda root, *args: asked.append(root) or "")
    with pytest.raises(ValueError, match="no base commit"):
        corpus_measures.entries_per_plan(1, date(2026, 12, 1))
    assert asked and set(asked) == {_project()}
