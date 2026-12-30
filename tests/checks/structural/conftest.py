"""A test tree's own class table stands in for the shipped one, which is read from the release (rec-6259)."""

from __future__ import annotations

import pytest

from tests.fixtures.structural_registry import class_table_under_root


@pytest.fixture(autouse=True)
def _class_table_of_the_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    class_table_under_root(monkeypatch)
