"""rec-6160 acceptance: eight more modules read their config file through its path role (T4.40 c42)."""

from __future__ import annotations

import importlib
from pathlib import Path

from scripts.checks.hygiene import _repo_paths

leg = importlib.import_module("scripts.checks.hygiene._config_role_reads")
_REPO = Path(__file__).resolve().parents[3]

CONVERTED = (
    "scripts/checks/contracts/_ops_rule_bindings.py",
    "scripts/checks/contracts/validate_persona_contracts.py",
    "scripts/checks/contracts/validate_write_time_enforcement_conformance.py",
    "scripts/checks/ops_governance/validate_dq_manifest_gate.py",
    "scripts/checks/ops_governance/validate_pydantic_yaml_drift.py",
    "scripts/ci/deploy_gate.py",
    "scripts/ci/ducklake_inputs.py",
    "scripts/ci/persona_image_changed.py",
)


def test_converted_modules_hold_no_roled_literal() -> None:
    loaded = leg._load(_REPO, None)
    assert isinstance(loaded, leg.Loaded)
    held = {m: leg.module_sites((_REPO / m).read_text(encoding="utf-8"), loaded.head, loaded.roles) for m in CONVERTED}
    assert {m: s for m, s in held.items() if s} == {}


def test_converted_modules_are_shipping_scans() -> None:
    patterns = leg._lambda_packaged()
    for rel in CONVERTED:
        assert (_REPO / rel).is_file()
        assert any(rel.startswith(t + "/") for t in _repo_paths.TREES)
        assert not leg._packaged(rel, patterns)
