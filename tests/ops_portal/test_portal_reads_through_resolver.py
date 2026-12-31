"""The rec portal and sync read through the path resolver (rec-5949, PLAN-ops-portal-sync-onto-resolver)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.ops_portal import (
    _common,
    closure_gate,
    decisions,
    execution_plans,
    rec_write_guidance,
    risk_scoring,
    source_registry,
    write_validators,
)
from scripts.ops_portal.trailer_closure_gate import merge_leg_refuses
from scripts.paths import contract, contract_schema, role, role_rel
from scripts.paths.at_ref import FORMER
from scripts.sync import ducklake_version, recommendations
from scripts.sync import ops as sync_ops
from tests.fixtures.portal_project import copy_from_checkout, portal_project  # noqa: F401
from tests.fixtures.project_root import fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[2]


def _modules() -> list[str]:
    found = [
        p.relative_to(REPO).as_posix()
        for base in ("scripts/ops_portal", "scripts/sync")
        for p in sorted((REPO / base).rglob("*.py"))
    ]
    return [*found, "scripts/ops_data_portal.py"]


def test_portal_and_sync_resolve_under_fixture_project(
    portal_project: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    import scripts.ops_data_portal as odp

    paths = [
        source_registry.part_paths()[1],
        rec_write_guidance._default_ops_yaml(),
        rec_write_guidance._default_glossary(),
        write_validators._glossary_path(),
        decisions._fidelity_baseline_path(),
        decisions._orphan_baseline_path(),
        risk_scoring._capabilities_yaml(),
        risk_scoring._coverage_xml(),
        execution_plans.execution_plans_jsonl(),
        odp._feature_flags_yaml(),
        sync_ops._logs_dir(),
        sync_ops._sync_rejects_log(),
        sync_ops._decisions_sync_rejects_log(),
        recommendations._local_recs_file(),
        ducklake_version.requirements_path(),
    ]
    for path in paths:
        assert portal_project in path.parents, path
    assert rec_write_guidance._default_rec_contract() == contract_schema("ops_recommendations.yaml")
    assert closure_gate.bookkeeping_prefixes() == (
        role_rel("plans"),
        role_rel("verification_registry") + "entries/",
        FORMER["verification_registry"] + "entries/",
    )

    def _listing() -> list[list[str]]:
        return [sorted(p.name for p in base.iterdir()) if base.is_dir() else [] for base in real_logs]

    real_logs = (REPO / "logs", REPO / "ontheloop" / ".local" / "logs")
    before = _listing()
    sync_ops._write_sync_reject({"id": "rec-x"}, "why")
    assert (portal_project / "ontheloop" / ".local" / "logs" / "debug" / "dq-sync-rejects.jsonl").is_file()
    assert before == _listing()


def test_no_root_or_gated_path_in_portal_and_sync() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    table, rows, index = loaded
    for module in _modules():
        text = (REPO / module).read_text(encoding="utf-8")
        sites = _repo_paths.path_sites(text, index, table) or []
        assert [(s.line, s.literal) for s in _repo_paths._gated(module, sites, rows)] == [], module
        assert root_sites(text)[0] == [], module


def test_retired_recs_constant_stays_cwd_relative_until_rec_4236() -> None:
    assert not _common.RECS_JSONL.is_absolute() and _common.RECS_JSONL.parts[0] == "logs"


def test_merge_leg_refuses_takes_a_prefix() -> None:
    changed = {"custom/plans/a.yaml"}
    assert merge_leg_refuses(changed, plan_prefix="custom/plans/") is True
    assert merge_leg_refuses(changed) is False
    assert merge_leg_refuses({"docs/plans/a.yaml"}) is True


def test_capabilities_cache_is_keyed_on_path(fixture_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(risk_scoring, "_capabilities_cache", None)
    copy_from_checkout(fixture_project, "config/agent/executor/capabilities.yaml")
    role("executor_capabilities").write_text("", encoding="utf-8")
    assert risk_scoring.load_capabilities() == {}
    from scripts.paths import use_project

    with use_project(REPO):
        assert risk_scoring.load_capabilities().get("boundary_patterns")
    assert contract("glossary.yaml").parent == fixture_project / "docs" / "contracts"


def test_artifact_resolution_fails_closed_without_a_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert closure_gate.artifact_exists("shard:anything") is False
    assert closure_gate.resolve_closure_artifact("shard:anything", "0" * 40) is False
