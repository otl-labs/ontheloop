"""Pytest plugin: a test that leaves a static ROOT on a lazy-root module fails itself at teardown (rec-6472).

The three watched modules resolve ROOT through PEP 562 __getattr__. A plain save/restore writes the resolved value into
the module __dict__, which shadows __getattr__ for the rest of the xdist worker and reds an unrelated later test.

Boundary: only the three ROOTs in LAZY_ROOTS are watched. validation_result.RESULT_PATH and
plan_obligations._CONTRACT_PATH derive from ROOT and are not watched.

The guard relies on pytest>=9.2.0 monkeypatch undo deleting a module attribute it added (requirements-fast.txt), so a
downgrade reads as a guard bug, not a leak. A run that clears addopts (-o addopts=) runs without the guard.

The check runs in a pytest_runtest_teardown wrapper, not an autouse fixture: it must follow every fixture finalizer,
including the monkeypatch undo.
"""

import sys
from collections.abc import Generator, Mapping
from types import ModuleType

import pytest

LAZY_ROOTS: tuple[tuple[str, str], ...] = (
    ("scripts.checks._common", "ROOT"),
    ("scripts.validate", "ROOT"),
    ("scripts.roadmap.plan_obligations", "ROOT"),
)


def pop_leaked(modules: Mapping[str, object]) -> list[str]:
    """Delete each static lazy root found on an already loaded module and return their dotted names."""
    leaked = []
    for module_name, attribute in LAZY_ROOTS:
        module = modules.get(module_name)
        if not isinstance(module, ModuleType):
            continue
        namespace = vars(module)
        if attribute in namespace:
            del namespace[attribute]
            leaked.append(f"{module_name}.{attribute}")
    return leaked


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None) -> Generator[None, object, object]:
    try:
        result = yield
    finally:
        leaked = pop_leaked(sys.modules)
    if leaked:
        pytest.fail(
            f"{item.nodeid} left a static root behind: {', '.join(leaked)}. Restore with monkeypatch.setattr, "
            "not a plain save/restore assignment.",
            pytrace=False,
        )
    return result
