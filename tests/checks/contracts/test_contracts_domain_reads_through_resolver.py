"""The shipping contracts checks read through the path resolver (rec-6021, PLAN-contracts-checks-onto-resolver)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.checks.contracts import (
    _amendment_retention,
    _rule_ratchet,
    _structural_assumptions,
    release_table,
    validate_mechanical_conflicts,
    validate_north_star,
    validate_persona_contracts,
    validate_telemetry_metadata_keys,
)
from scripts.checks.hygiene import _repo_paths
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.paths import role_rel, use_project
from tests.fixtures.project_root import make_fixture_project

REPO = Path(__file__).resolve().parents[3]
DOMAIN = "scripts/checks/contracts/"
NEW_ROLES = {
    "audit_prompts": "docs/audit-prompts/",
    "data_quality": "config/agent/data_quality/",
    "docs_agents_md": "docs/AGENTS.md",
    "field_semantics": "config/ops_verbs/field_semantics.yaml",
    "field_semantics_static": "config/ops_verbs/field_semantics.static.yaml",
    "parser_versions": "config/session_capture/parser_versions.yaml",
    "prompt_compliance": "scripts/prompt_compliance.py",
    "readme": "README.md",
    "venv_python": "bin/venv-python",
}
GUARD = "scripts/checks/contracts/validate_tier_a_amendment_guard.py"


def _domain_modules() -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", DOMAIN], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True
    )
    return [p for p in done.stdout.split() if p.endswith(".py") and "/" not in p[len(DOMAIN) :]]


def _shipped(table: object) -> list[str]:
    return [m for m in _domain_modules() if _repo_paths._shipping_module(table, m)]


def test_contracts_domain_holds_zero_sites() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    table, rows, index = loaded
    shipped = _shipped(table)
    assert shipped
    for module in shipped:
        sites = _repo_paths.path_sites((REPO / module).read_text(encoding="utf-8"), index, table) or []
        assert [(s.line, s.literal) for s in _repo_paths._gated(module, sites, rows)] == [], module


def test_no_file_location_root_in_contracts_domain() -> None:
    loaded = _repo_paths._load(REPO)
    assert loaded is not None
    for module in _shipped(loaded[0]):
        assert root_sites((REPO / module).read_text(encoding="utf-8"))[0] == [], module


def test_contract_names_are_byte_identical() -> None:
    for name, path in NEW_ROLES.items():
        assert role_rel(name) == path, name
    assert _amendment_retention._POPULATION_REL == "docs/contracts/contract-population.yaml"
    assert _structural_assumptions._CONTRACT_REL == "docs/contracts/structural-assumptions.yaml"
    assert validate_mechanical_conflicts._GIT_OPS == "docs/contracts/git-ops.yaml"
    assert validate_north_star._REL == "docs/contracts/north-star.yaml"
    assert validate_persona_contracts._INDEX_REL == "docs/contracts/executor-personas.yaml"
    assert validate_telemetry_metadata_keys._REGISTRY_REL == "docs/contracts/telemetry-metadata-keys.yaml"
    assert _rule_ratchet.registry_rel() == "config/agent/data_quality/source_registry.yaml"
    assert _rule_ratchet.field_semantics_rel() == "config/ops_verbs/field_semantics.yaml"


def test_contracts_checks_follow_active_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_fixture_project(tmp_path)
    star = project / "docs" / "contracts" / "north-star.yaml"
    star.parent.mkdir(parents=True)
    star.write_text("{unterminated", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    failed: list[str] = []
    with use_project(project):
        validate_north_star.validate_north_star(failed)
    assert failed
    assert str(star) in capsys.readouterr().out


def test_tier_a_guard_is_repository_only_with_reason() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    row = table.resolve(GUARD)
    assert row is not None and row.bucket == "repository_only"
    reason = row.reason
    assert reason is not None and reason["repository_only"] == "no_adopter_subject"
    assert reason["until"] == {"tier_item": "T4.24"}


def test_repository_path_rules_hold() -> None:
    findings: list[str] = []
    _repo_paths.check_repo_paths(REPO, None, findings)
    assert findings == []
