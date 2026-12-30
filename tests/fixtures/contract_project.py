"""A throwaway project that holds contracts, their release rows and this repository's identity list (rec-7027)."""

from __future__ import annotations

from pathlib import Path

from scripts.checks.contracts import release_table
from scripts.paths import ProjectPaths, contract, resolve
from scripts.paths.contracts import CONTRACTS_REL
from tests.fixtures.project_root import make_fixture_project

_IDENTITY = "public-identity.yaml"


def contract_project(tmp_path: Path, rows: dict[str, str], texts: dict[str, str]) -> tuple[ProjectPaths, release_table.Table]:
    """The project and its release table: a files row for each entry of rows, a contract file for each entry of texts."""
    project = resolve(make_fixture_project(tmp_path))
    contracts = project.project_root / CONTRACTS_REL
    contracts.mkdir(parents=True, exist_ok=True)
    for name, text in {_IDENTITY: contract(_IDENTITY).read_text(encoding="utf-8"), **texts}.items():
        (contracts / name).write_text(text, encoding="utf-8")
    files = "".join(f"  {CONTRACTS_REL}/{name}: {row}\n" for name, row in rows.items())
    (contracts / "release-classification.yaml").write_text(f"directories: {{}}\nfiles:\n{files}", encoding="utf-8")
    return project, release_table.load(contracts / "release-classification.yaml")
