"""validate_contract_drift parses contracts through the shared libyaml loader (rec-5372)."""

from __future__ import annotations

from pathlib import Path

_REAL_CONTRACTS_DIR = Path(__file__).resolve().parents[4] / "docs" / "contracts"


def test_contract_parses_go_through_parse_yaml_and_live_tree_passes(real_tree_run) -> None:
    assert real_tree_run.contract_parses >= len(list(_REAL_CONTRACTS_DIR.glob("*.yaml")))
    assert real_tree_run.failed == ()
