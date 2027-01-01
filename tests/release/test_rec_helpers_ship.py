"""The three rec helpers that shipped code imports ship with it: trailer parser, episode lookup, relevance check."""

from __future__ import annotations

import pytest

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

HELPERS = ("scripts.rec_episode", "scripts.rec_relevance", "scripts.rec_trailer")


@pytest.mark.parametrize("module", HELPERS)
def test_the_helper_ships(module: str) -> None:
    row = release_table.load(_common.ROOT / release_table.CONTRACT_REL).resolve(module.replace(".", "/") + ".py")
    assert row is not None and (row.kind, row.bucket) == ("bucket", "core_engine")


def test_no_shipped_code_imports_a_helper_that_stays_here() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    importers = {name for name, targets in side.imports.items() if set(HELPERS) & set(targets)}
    assert {"scripts.checks._budget_recs", "scripts.checks.verification.validate_merge_step"} <= importers
    assert sorted(edge for edge in side.edges if set(edge) & set(HELPERS)) == []
