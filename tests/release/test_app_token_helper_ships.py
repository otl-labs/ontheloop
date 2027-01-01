"""The GitHub App token helper that the shipped verdict adapter imports ships with it; the Lambda handlers beside it stay."""

from __future__ import annotations

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

HELPER = "src.data.handlers.github_app_token"


def test_no_shipped_code_imports_the_token_helper_from_code_that_stays() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert HELPER in side.imports["scripts.personas.app_token"]
    assert sorted(edge for edge in side.edges if HELPER in edge) == []


def test_the_helper_ships_and_the_lambda_handler_beside_it_stays() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    rows = [table.resolve(f"src/data/handlers/{name}.py") for name in ("github_app_token", "workflow_dispatcher_handler")]
    assert [row and (row.kind, row.bucket) for row in rows] == [("bucket", "core_engine"), ("bucket", "repository_only")]
