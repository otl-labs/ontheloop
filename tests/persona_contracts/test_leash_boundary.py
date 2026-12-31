"""The leash's own enforcers are executor boundary paths: a rec targeting them is never automatable."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks.contracts import validate_persona_contracts
from scripts.ops_portal import risk_scoring
from scripts.paths import role_rel

LEASH_PATHS = [
    "scripts/persona_contracts/render.py",
    "scripts/personas/persona_index.py",
    "ontheloop/agents/personas.yaml",
    "scripts/checks/contracts/validate_persona_contracts.py",
    "scripts/checks/contracts/validate_persona_contract_binding.py",
    "tests/persona_contracts/test_render.py",
    "tests/checks/contracts/test_validate_persona_contract_binding.py",
]


@pytest.mark.parametrize("path", LEASH_PATHS)
def test_rec_targeting_leash_path_is_not_automatable(path: str) -> None:
    risk_scoring._capabilities_cache = None
    with patch.object(risk_scoring, "_compute_risk_score", return_value=0.0):
        assert risk_scoring.compute_automatable(path, "S") is False
    risk_scoring._capabilities_cache = None


def test_unrelated_path_stays_automatable_under_the_same_patch() -> None:
    risk_scoring._capabilities_cache = None
    with patch.object(risk_scoring, "_compute_risk_score", return_value=0.0):
        assert risk_scoring.compute_automatable("scripts/unrelated_helper.py", "S") is True
    risk_scoring._capabilities_cache = None


@pytest.mark.parametrize("path", ["scripts/personas/persona_index.py", "ontheloop/agents/personas.yaml"])
def test_an_index_file_off_the_boundary_list_fails(tmp_path: Path, path: str) -> None:
    rel = role_rel("executor_capabilities")
    lines = (Path(__file__).resolve().parents[2] / rel).read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if line.split("#")[0].strip() not in (f"- {path}", "- scripts/personas/")]
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_text("".join(kept), encoding="utf-8")
    assert [f for f in validate_persona_contracts._leash_failures(tmp_path) if path in f]
