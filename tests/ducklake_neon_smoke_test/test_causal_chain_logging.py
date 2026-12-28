"""The causal-chain command is silent while it runs and leaves its caller's logging as it was (rec-6491)."""

from __future__ import annotations

import logging
import runpy
from collections.abc import Iterator
from typing import Any

import pytest

from scripts.ducklake_smoke import lambda_telemetry_causal_chain as probe


@pytest.fixture(autouse=True)
def _own_logging_level() -> Iterator[None]:
    previous = logging.root.manager.disable
    logging.disable(logging.WARNING)
    yield
    logging.disable(previous)


@pytest.fixture
def during(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The level in force when the command first reaches the network, which this fixture makes unreachable."""
    seen: list[int] = []

    def unreachable(*a: Any, **k: Any) -> Any:
        seen.append(logging.root.manager.disable)
        raise ConnectionError

    monkeypatch.setattr(probe.golden, "live_env", unreachable)
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return seen


def test_main_restores_the_logging_disable_level(during: list[int]) -> None:
    assert probe.main(["--no-alarms"]) == 3
    assert during == [logging.CRITICAL] and logging.root.manager.disable == logging.WARNING


def test_the_command_line_ends_with_logging_still_disabled(monkeypatch: pytest.MonkeyPatch, during: list[int]) -> None:
    monkeypatch.setattr("sys.argv", ["causal_chain", "--no-alarms"])
    with pytest.raises(SystemExit) as exited:
        runpy.run_module("scripts.ducklake_smoke.lambda_telemetry_causal_chain", run_name="__main__")
    assert exited.value.code == 3 and during == [logging.CRITICAL]
    assert logging.root.manager.disable == logging.CRITICAL, "a late warning at interpreter exit would be printed"
