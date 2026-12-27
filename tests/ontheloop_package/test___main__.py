"""python -m ontheloop exits with the otl command's own code."""

from __future__ import annotations

import importlib
import runpy

import pytest

from tests.fixtures.package_import import package_from_source


def test_running_the_package_exits_with_the_command_code(monkeypatch: pytest.MonkeyPatch) -> None:
    with package_from_source():
        monkeypatch.setattr(importlib.import_module("ontheloop.cli"), "main", lambda: 7)
        with pytest.raises(SystemExit) as stop:
            runpy.run_module("ontheloop", run_name="__main__")
        assert stop.value.code == 7
