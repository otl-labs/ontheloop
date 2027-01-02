"""The verdict chain reads only a named project, as run.py's pin names one on a runner, so these tests name the checkout."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from ontheloop.paths import use_project
from tests.fixtures.project_root import fixture_project  # noqa: F401 - for this folder's tests


@pytest.fixture(autouse=True)
def checkout_project() -> Iterator[Path]:
    """This checkout as the named project, for this folder and for tests/persona_contracts."""
    with use_project(Path(__file__).resolve().parents[2]) as paths:
        yield paths.project_root
