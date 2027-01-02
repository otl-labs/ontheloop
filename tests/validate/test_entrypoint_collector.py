"""The fast tier's process runs its checks with Python's garbage collector off; no other mode does."""

from __future__ import annotations

import gc
import sys
from collections.abc import Iterator

import pytest

from tests.fixtures.validate_module import _validate


@pytest.fixture(autouse=True)
def _collector_restored() -> Iterator[None]:
    gc.enable()
    yield
    gc.enable()


@pytest.mark.parametrize(("argv", "collecting"), [(["validate", "--pre"], False), (["validate"], True)])
def test_only_the_fast_tier_switches_the_collector_off(
    argv: list[str], collecting: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr("scripts.checks.deps.fast_tier_env.reexec_pre_if_needed", lambda *_args: None)
    monkeypatch.setattr(_validate, "main", lambda: seen.append(gc.isenabled()))
    _validate._entrypoint()
    assert seen == [collecting]
