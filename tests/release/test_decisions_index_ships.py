"""The decisions index generator that the shipped freshness check imports ships with it."""

from __future__ import annotations

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

MODULE = "scripts.decisions_index"


def test_no_shipped_code_imports_an_index_that_stays_here() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert MODULE in side.imports["scripts.checks.decisions.validate_decisions_index_freshness"]
    assert sorted(edge for edge in side.edges if MODULE in edge) == []


def test_the_index_generator_ships() -> None:
    row = release_table.load(_common.ROOT / release_table.CONTRACT_REL).resolve("scripts/decisions_index.py")
    assert row and (row.kind, row.bucket) == ("bucket", "core_engine")
