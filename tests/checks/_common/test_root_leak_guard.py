"""Tests for the tests.fixtures.root_leak teardown guard (rec-6472)."""

import importlib
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests.fixtures import root_leak

PLUGIN_NAME = "tests.fixtures.root_leak"


def _lazy_modules() -> list[ModuleType]:
    return [importlib.import_module(name) for name, _ in root_leak.LAZY_ROOTS]


def _drive_teardown(item: pytest.Item) -> None:
    hook = root_leak.pytest_runtest_teardown(item, None)
    next(hook)
    with pytest.raises(StopIteration):
        hook.send(None)


def test_planted_root_is_reported_and_removed(tmp_path: Path) -> None:
    modules = _lazy_modules()
    for module in modules:
        vars(module)["ROOT"] = tmp_path

    leaked = root_leak.pop_leaked(sys.modules)

    assert leaked == [f"{name}.{attribute}" for name, attribute in root_leak.LAZY_ROOTS]
    assert all("ROOT" not in vars(module) for module in modules)


def test_absent_root_is_silent() -> None:
    _lazy_modules()

    assert root_leak.pop_leaked(sys.modules) == []


def test_monkeypatch_undo_leaves_nothing(tmp_path: Path) -> None:
    modules = _lazy_modules()
    with pytest.MonkeyPatch.context() as patch:
        for module in modules:
            patch.setattr(module, "ROOT", tmp_path)

    assert root_leak.pop_leaked(sys.modules) == []


def test_plain_restore_is_reported(tmp_path: Path) -> None:
    module = _lazy_modules()[0]
    original = module.ROOT
    vars(module)["ROOT"] = tmp_path
    vars(module)["ROOT"] = original

    assert root_leak.pop_leaked(sys.modules) == [".".join(root_leak.LAZY_ROOTS[0])]


def test_teardown_hook_fails_leaking_test(request: pytest.FixtureRequest, tmp_path: Path) -> None:
    module = _lazy_modules()[0]
    vars(module)["ROOT"] = tmp_path

    with pytest.raises(pytest.fail.Exception) as failure:
        _drive_teardown(request.node)

    assert request.node.nodeid in str(failure.value)
    assert ".".join(root_leak.LAZY_ROOTS[0]) in str(failure.value)
    assert "ROOT" not in vars(module)


def test_teardown_hook_silent_when_clean(request: pytest.FixtureRequest) -> None:
    _lazy_modules()

    _drive_teardown(request.node)


def test_hook_registered_for_session(request: pytest.FixtureRequest) -> None:
    assert request.config.pluginmanager.get_plugin(PLUGIN_NAME) is root_leak


def test_none_module_entry_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, root_leak.LAZY_ROOTS[1][0], None)

    assert root_leak.pop_leaked(sys.modules) == []
