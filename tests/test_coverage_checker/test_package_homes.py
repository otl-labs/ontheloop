"""Where a module of a nested source root (packages/x/src/pkg/a/b.py) is tested."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import test_coverage_checker as tcc
from tests.fixtures.declared_testpaths import declare_source_roots


@pytest.mark.parametrize(
    ("module", "on_disk", "home"),
    [
        ("paths/roots.py", ["tests/test_paths_roots.py", "tests/paths/test_roots.py"], "tests/test_paths_roots.py"),
        ("paths/roots.py", ["tests/paths/test_roots.py", "tests/test_roots.py"], "tests/paths/test_roots.py"),
        ("paths/roots.py", ["tests/paths/roots/test_a.py"], "tests/paths/roots"),
        ("paths/roots.py", ["tests/paths/roots/helper.py"], "tests/paths/test_roots.py"),
        ("paths/roots.py", ["tests/pkg_package/test_roots.py"], "tests/paths/test_roots.py"),
        ("common/config.py", ["tests/test_config.py"], "tests/test_config.py"),
        ("cli.py", ["tests/pkg_package/test_cli.py"], "tests/pkg_package/test_cli.py"),
        ("cli.py", ["tests/pkg_package/test_cli.py", "tests/test_cli.py"], "tests/test_cli.py"),
        ("cli.py", [], "tests/test_cli.py"),
    ],
)
def test_a_package_module_prefers_the_home_it_had(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, module: str, on_disk: list[str], home: str
) -> None:
    declare_source_roots(tmp_path, "scripts", "packages/x/src/pkg")
    for rel in on_disk:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("", encoding="utf-8")
    monkeypatch.setattr(tcc, "ROOT", tmp_path)
    assert tcc.map_source_to_test(tmp_path / "packages/x/src/pkg" / module) == tmp_path / home


def test_a_planned_test_is_the_home_of_a_new_package_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    declare_source_roots(tmp_path, "scripts", "packages/x/src/pkg")
    monkeypatch.setattr(tcc, "ROOT", tmp_path)
    planned = tmp_path / "tests/pkg_package/test_cli.py"
    found = tcc.map_source_to_test(tmp_path / "packages/x/src/pkg/cli.py", planned=frozenset({planned.resolve()}))
    assert found == planned
