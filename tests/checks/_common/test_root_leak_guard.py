"""Tests for the tests.fixtures.root_leak teardown guard (rec-6472)."""

import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests.fixtures import root_leak

PLUGIN_NAME = "tests.fixtures.root_leak"


@pytest.fixture
def lazy_modules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[ModuleType]:
    """Stand-ins for the watched modules: importing the real ones here leaks them to other tests on the worker."""
    modules = []
    for name, attribute in root_leak.LAZY_ROOTS:
        module = ModuleType(name)

        def lazy(requested: str, attribute: str = attribute) -> Path:
            if requested == attribute:
                return tmp_path / "resolved"
            raise AttributeError(requested)

        vars(module)["__getattr__"] = lazy
        monkeypatch.setitem(sys.modules, name, module)
        modules.append(module)
    return modules


def _drive_teardown(item: pytest.Item) -> None:
    hook = root_leak.pytest_runtest_teardown(item, None)
    next(hook)
    with pytest.raises(StopIteration):
        hook.send(None)


def test_planted_root_is_reported_and_removed(lazy_modules: list[ModuleType], tmp_path: Path) -> None:
    for module in lazy_modules:
        vars(module)["ROOT"] = tmp_path

    leaked = root_leak.pop_leaked(sys.modules)

    assert leaked == [f"{name}.{attribute}" for name, attribute in root_leak.LAZY_ROOTS]
    assert all("ROOT" not in vars(module) for module in lazy_modules)


def test_absent_root_is_silent(lazy_modules: list[ModuleType]) -> None:
    assert root_leak.pop_leaked(sys.modules) == []


def test_monkeypatch_undo_leaves_nothing(lazy_modules: list[ModuleType], tmp_path: Path) -> None:
    with pytest.MonkeyPatch.context() as patch:
        for module in lazy_modules:
            patch.setattr(module, "ROOT", tmp_path)

    assert root_leak.pop_leaked(sys.modules) == []


def test_plain_restore_is_reported(lazy_modules: list[ModuleType], tmp_path: Path) -> None:
    module = lazy_modules[0]
    original = module.ROOT
    vars(module)["ROOT"] = tmp_path
    vars(module)["ROOT"] = original

    assert root_leak.pop_leaked(sys.modules) == [".".join(root_leak.LAZY_ROOTS[0])]


def test_teardown_hook_fails_leaking_test(
    request: pytest.FixtureRequest, lazy_modules: list[ModuleType], tmp_path: Path
) -> None:
    module = lazy_modules[0]
    vars(module)["ROOT"] = tmp_path

    with pytest.raises(pytest.fail.Exception) as failure:
        _drive_teardown(request.node)

    assert request.node.nodeid in str(failure.value)
    assert ".".join(root_leak.LAZY_ROOTS[0]) in str(failure.value)
    assert "ROOT" not in vars(module)


def test_teardown_hook_silent_when_clean(request: pytest.FixtureRequest, lazy_modules: list[ModuleType]) -> None:
    _drive_teardown(request.node)


def test_hook_registered_for_session(request: pytest.FixtureRequest) -> None:
    assert request.config.pluginmanager.get_plugin(PLUGIN_NAME) is root_leak


def test_none_module_entry_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, root_leak.LAZY_ROOTS[1][0], None)

    assert root_leak.pop_leaked(sys.modules) == []


def test_guard_tests_do_not_import_the_watched_modules(tmp_path: Path) -> None:
    probe = (
        "import sys, pytest\n"
        f"code = pytest.main([{__file__!r}, '-q', '-o', 'cache_dir={tmp_path.as_posix()}', '-k', 'not do_not_import'])\n"
        "loaded = sorted({'scripts.validate', 'scripts.roadmap.plan_obligations'} & set(sys.modules))\n"
        "sys.exit(f'guard tests loaded {loaded}' if loaded else code)\n"
    )

    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stdout + result.stderr
