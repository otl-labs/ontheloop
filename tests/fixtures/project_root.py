"""A throwaway project root and the single override point tests use instead of patching a root constant (rec-5824)."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from scripts.paths import use_project
from scripts.paths.roles import PROJECT_ROLES
from scripts.paths.roots import files

_REPO = Path(__file__).resolve().parents[2]


def project_file_rel() -> str:
    return files().project_file


def make_fixture_project(tmp_path: Path) -> Path:
    """Write the settings file at the resolver's files.project_file under tmp_path and return the project root."""
    root = tmp_path / "project"
    settings = root / project_file_rel()
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("schema_version: 1\n", encoding="utf-8")
    return root


def with_own_roles(root: Path) -> Path:
    """Give a fixture project this repository's own role table, for a check that only this repository runs."""
    table = (root / project_file_rel()).parent / PROJECT_ROLES
    table.parent.mkdir(exist_ok=True)
    shutil.copyfile(_REPO / Path(project_file_rel()).parent / PROJECT_ROLES, table)
    return root


@pytest.fixture
def fixture_project(tmp_path: Path) -> Iterator[Path]:
    root = make_fixture_project(tmp_path)
    with use_project(root):
        yield root
