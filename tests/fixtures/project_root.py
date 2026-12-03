"""A throwaway project root and the single override point tests use instead of patching a root constant (rec-5824)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

from scripts.paths import use_project
from scripts.paths.roots import CONTRACT_REL

_REAL_CONTRACT = Path(__file__).resolve().parents[2] / CONTRACT_REL


def project_file_rel() -> str:
    body = yaml.safe_load(_REAL_CONTRACT.read_text(encoding="utf-8"))
    return str(body["files"]["project_file"])


def make_fixture_project(tmp_path: Path) -> Path:
    """Write the settings file at the real contract's files.project_file under tmp_path and return the project root."""
    root = tmp_path / "project"
    settings = root / project_file_rel()
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("schema_version: 1\n", encoding="utf-8")
    return root


@pytest.fixture
def fixture_project(tmp_path: Path) -> Iterator[Path]:
    root = make_fixture_project(tmp_path)
    with use_project(root):
        yield root
