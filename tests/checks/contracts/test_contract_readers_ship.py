"""The four contract readers ship, so no shipped module needs one that stays behind (rec-7882, first group of rec-6718)."""

from __future__ import annotations

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

READERS = ("contract_rules", "contracts", "contracts_enforcement", "contracts_schema")


def test_each_contract_reader_ships_as_engine_code() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    rows = {name: table.resolve(f"scripts/{name}.py") for name in READERS}
    assert {name: row and (row.kind, row.bucket) for name, row in rows.items()} == dict.fromkeys(
        READERS, ("bucket", "core_engine")
    )


def test_no_release_boundary_import_touches_a_contract_reader() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    names = {f"scripts.{name}" for name in READERS}
    assert names <= side.imports.keys()
    importers = {importer for importer, targets in side.imports.items() if names & set(targets)}
    assert importers
    assert [edge for edge in sorted(side.edges) if names & set(edge)] == []
