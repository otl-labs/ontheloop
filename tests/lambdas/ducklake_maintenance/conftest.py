"""The maintenance function reads its own bucket from DUCKLAKE_DATA_PATH, which Terraform always sets."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _own_data_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", "s3://agent-platform-data-lake/ducklake/")
