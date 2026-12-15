"""A fixture_project seeded with the role and contract targets the rec portal reads at call time (rec-5949)."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from scripts.paths import use_project
from tests.fixtures.project_root import make_fixture_project, project_file_rel

_CHECKOUT = Path(__file__).resolve().parents[2]

PORTAL_TARGETS = (
    "config/agent/data_quality/source_registry.yaml",
    "config/agent/data_quality/ops.yaml",
    "config/agent/executor/capabilities.yaml",
    "config/feature_flags.yaml",
    "docs/contracts/glossary.yaml",
)


def copy_from_checkout(root: Path, *rels: str) -> None:
    """Copy each relative target from this checkout into root unless a test already wrote it there."""
    for rel in rels:
        dest = root / rel
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_CHECKOUT / rel, dest)


@contextmanager
def use_project_at(root: Path) -> Iterator[Path]:
    """Make an existing directory a project root (the settings file written if absent) and activate it, nothing seeded."""
    settings = root / project_file_rel()
    if not settings.exists():
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text("schema_version: 1\n", encoding="utf-8")
    with use_project(root):
        yield root


@contextmanager
def use_portal_root(root: Path) -> Iterator[Path]:
    """Make an existing directory a project root seeded with every portal target a test did not write, and activate it."""
    with use_project_at(root):
        copy_from_checkout(root, *PORTAL_TARGETS)
        yield root


@pytest.fixture
def portal_project(tmp_path: Path) -> Iterator[Path]:
    root = make_fixture_project(tmp_path)
    copy_from_checkout(root, *PORTAL_TARGETS)
    with use_project(root):
        yield root
