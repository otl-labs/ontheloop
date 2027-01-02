"""The repository's GitHub name ships as a lookup: shipped code finds it in the environment or the project's settings."""

from __future__ import annotations

from pathlib import Path

from scripts.checks import _common
from scripts.checks.contracts import release_import_boundary, release_table

LOOKUP, ENVIRONMENT = "scripts.github_repository", "scripts.repo_identity"


def _rel(module: str) -> str:
    return module.replace(".", "/") + ".py"


def test_shipped_code_imports_no_repository_name_that_stays() -> None:
    side = release_import_boundary.read_side(_common.ROOT)
    assert LOOKUP in side.imports["scripts.session.github_readiness"]
    assert sorted(edge for edge in side.edges if LOOKUP in edge or ENVIRONMENT in edge) == []


def test_both_lookup_modules_ship_and_name_no_repository() -> None:
    table = release_table.load(_common.ROOT / release_table.CONTRACT_REL)
    for module in (LOOKUP, ENVIRONMENT):
        row = table.resolve(_rel(module))
        assert row and (row.kind, row.bucket) == ("bucket", "core_engine"), module
        assert "otl-labs" not in Path(_common.ROOT, _rel(module)).read_text(encoding="utf-8"), module
