"""The shipping misc, roadmap and ops_governance checks read through the path resolver (rec-6023)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.checks import registry
from scripts.checks.contracts import release_table
from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.checks.ops_governance.validate_dq_manifest_gate import validate_dq_manifest_gate
from scripts.checks.ops_governance.validate_pydantic_yaml_drift import validate_pydantic_yaml_drift
from scripts.checks.ops_governance.validate_rec_relevance_contract import validate_rec_relevance_contract
from scripts.checks.roadmap import validate_approval_routing
from scripts.checks.roadmap.validate_plan_documents import validate_plan_documents
from scripts.checks.roadmap.validate_tier_floor import validate_tier_floor
from tests.fixtures.project_root import fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[3]
DOMAINS = ("scripts/checks/misc/", "scripts/checks/roadmap/", "scripts/checks/ops_governance/")
DETECTORS = "scripts/checks/misc/sensitive_value_detectors.py"


def _modules(domain: str) -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", domain], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    )
    return [p for p in done.stdout.split() if p.endswith(".py") and "/" not in p[len(domain) :]]


def _shipped(table: object, domain: str) -> list[str]:
    return [m for m in _modules(domain) if _repo_paths._shipping_module(table, m)]


def test_misc_roadmap_and_ops_governance_domains_hold_zero_sites() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    table, rows, index = loaded
    for domain in DOMAINS:
        shipped = _shipped(table, domain)
        assert shipped, domain
        for module in shipped:
            text = (REPO / module).read_text(encoding="utf-8")
            assert root_sites(text)[0] == [], module
            sites = _repo_paths.path_sites(text, index, table) or []
            assert [(s.line, s.literal) for s in _repo_paths._gated(module, sites, rows)] == [], module


def test_detector_ratchet_is_upstream_release_qa() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    row = table.resolve(DETECTORS)
    assert row is not None and row.bucket == "repository_only"
    assert row.reason is not None and row.reason["repository_only"] == "upstream_release_qa"


def test_dq_reads_resolve_under_fixture_project(
    fixture_project: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    failed: list[str] = []
    validate_pydantic_yaml_drift(failed)
    assert failed == ["Pydantic-YAML drift"]
    dq = fixture_project / "config" / "agent" / "data_quality"
    (dq / "decisions").mkdir(parents=True)
    (dq / "ops.yaml").write_text(
        (
            "tables:\n  ops_recommendations:\n    columns:\n      title:\n"
            "        tests:\n          - not_null:\n              enforced: true\n"
        ),
        encoding="utf-8",
    )
    (dq / "decisions" / "ops_recommendations.yaml").write_text(
        "table: ops_recommendations\nfields:\n  title:\n    enforcement_ready: NEEDS_WRITE_FIX\n", encoding="utf-8"
    )
    registry.pop_declaration()
    gate_failed: list[str] = []
    validate_dq_manifest_gate(gate_failed)
    registry.pop_declaration()
    assert gate_failed


def test_rec_relevance_contract_resolves_under_fixture_project(
    fixture_project: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (fixture_project / "docs" / "contracts").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    failed: list[str] = []
    validate_rec_relevance_contract(failed)
    assert len(failed) == 1 and "not found" in failed[0]


def test_plan_directory_reads_resolve_under_fixture_project(
    fixture_project: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],  # noqa: F811
) -> None:
    (fixture_project / "docs" / "plans").mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    for check in (validate_plan_documents, validate_tier_floor):
        failed: list[str] = []
        check(failed)
        assert failed == []
        assert "PASS: no PLAN-*.yaml files to validate." in capsys.readouterr().out
        registry.pop_declaration()


def test_approval_routing_sidecar_prefix_follows_plans_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validate_approval_routing, "role_rel", lambda name: "elsewhere/plans/")
    monkeypatch.setattr(validate_approval_routing.approved_text, "sidecar_state", lambda slug, root, base: "added")
    seen: list[str] = []
    monkeypatch.setattr(validate_approval_routing, "_leg_b_slug", lambda slug, root, base: seen.append(slug) or [])
    findings = validate_approval_routing._leg_b(
        REPO, "origin/main", ["elsewhere/plans/approved/demo.yaml", "docs/plans/approved/stale.yaml"]
    )
    assert findings == []
    assert seen == ["demo"]
