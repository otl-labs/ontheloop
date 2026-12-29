"""Every table contract keeps valid row rules in its shipped form. No table contract names an evaluator, so the run of each
shipped contract's own check (test_shipped_contract_form.py) never reads a table's rules."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from scripts.checks.contracts import _rule_grammar, _rule_ratchet, release_table
from scripts.paths import CONTRACTS_REL
from scripts.release import shipped_contract

REPO = Path(__file__).resolve().parents[2]
SHIPS = "release_schema_defaults"


@pytest.fixture(scope="module")
def shipped_contracts(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("shipped") / "contracts"
    shutil.copytree(REPO / CONTRACTS_REL, folder)
    rows = release_table.load(REPO / release_table.CONTRACT_REL)
    for path in folder.glob("*.yaml"):
        row = rows.resolve(f"{CONTRACTS_REL}/{path.name}")
        if row is not None and (row.bucket == SHIPS or SHIPS in row.parts):
            path.write_text(shipped_contract.shipped_form(path.name, path.read_text(encoding="utf-8")), encoding="utf-8")
    return folder


def _errors(contracts: Path) -> dict[str, list[str]]:
    found = {}
    for table in _rule_ratchet.in_scope_tables(REPO):
        fields, intents, table_class = _rule_grammar.read_table(table, contracts, REPO)
        found[table] = _rule_grammar.grammar_errors(table, table_class, fields, intents, REPO)
    return found


def test_every_shipped_table_keeps_valid_rules(shipped_contracts: Path) -> None:
    found = _errors(shipped_contracts)
    assert "ops_recommendations" in found and {table: errors for table, errors in found.items() if errors} == {}


def test_an_owner_lost_on_the_way_is_found(shipped_contracts: Path, tmp_path: Path) -> None:
    contracts = tmp_path / "contracts"
    shutil.copytree(shipped_contracts, contracts)
    path = contracts / "ops_recommendations.yaml"
    text = path.read_text(encoding="utf-8")
    lost = text.replace("owner: scripts/ops_portal/write_validators.py", "note: x")
    assert lost != text
    path.write_text(lost, encoding="utf-8")
    assert any("needs an owner" in error for error in _errors(contracts)["ops_recommendations"])
