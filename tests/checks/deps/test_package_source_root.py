"""A module under a nested source root is type-checked, coverage-floored, selected and import-checked (rec-6814)."""

from __future__ import annotations

import configparser
import subprocess
from pathlib import Path

import pytest

from scripts import dependency_graph, import_governance, test_coverage_checker
from scripts.checks import _common, _scaffolding, _schema
from scripts.checks._source_roots import SourceRoot, SourceRootsError, path_to_module, require_source_roots
from scripts.checks.deps import affected_tests, validate_pre_glob_closure, validate_vendor_sdk_boundary
from scripts.checks.misc import validate_diff_coverage
from scripts.checks.typing import mypy_baseline
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths

PACKAGE = "packages/ontheloop-py/src/ontheloop"
PROBE = f"{PACKAGE}/area/probe.py"
RULE = "importlinter:contract:ontheloop-never-imports-the-repository"


def _write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    declare_testpaths(tmp_path, "tests")
    declare_source_roots(tmp_path, "scripts", PACKAGE)
    _write(tmp_path, "ontheloop/project.yaml", "slug: probe\n")
    for init in ("scripts", PACKAGE, f"{PACKAGE}/area"):
        _write(tmp_path, f"{init}/__init__.py", "")
    _write(tmp_path, PROBE, "from scripts import tool\n\n\ndef twice(n: int) -> int:\n    return str(n) + tool.NAME\n")
    _write(tmp_path, "scripts/tool.py", 'NAME = "x"\n')
    _write(tmp_path, "scripts/user.py", "from ontheloop.area.probe import twice\n\nBAD: str = twice(2)\n")
    _write(tmp_path, "tests/area/test_probe.py", "from ontheloop.area.probe import twice\n\n\ndef test_t():\n    twice(1)\n")
    live = configparser.ConfigParser()
    live.read(_common.ROOT / ".importlinter", encoding="utf-8")
    rule = configparser.ConfigParser()
    rule["importlinter"] = {"root_packages": "\nscripts\nontheloop"}
    rule[RULE] = {k: v.replace("\nsrc", "") for k, v in live[RULE].items()}
    with (tmp_path / ".importlinter").open("w", encoding="utf-8") as handle:
        rule.write(handle)
    for module in (_common, import_governance, test_coverage_checker):
        monkeypatch.setattr(module, "ROOT", tmp_path)
    return tmp_path


def test_a_package_module_is_typed_covered_selected_and_import_checked(tree: Path) -> None:
    failed: list[str] = []
    assert mypy_baseline._run_mypy(failed) == {PROBE: 1, "scripts/user.py": 1}
    assert failed == []

    assert test_coverage_checker.get_changed_source_files([PROBE], root=tree) == [tree / PROBE]
    assert test_coverage_checker.map_source_to_test(tree / PROBE) == tree / "tests/area/test_probe.py"

    result = affected_tests.derive_affected_tests([("M", PROBE)], repo_root=tree)
    assert result["selected"] == ["tests/area/test_probe.py"]
    assert not result["manifest"].get("fallback")

    passed, output = import_governance.run_import_contracts()
    assert not passed and "ontheloop.area.probe -> scripts.tool" in output
    _write(tree, PROBE, "def twice(n: int) -> int:\n    return 2 * n\n")
    assert import_governance.run_import_contracts()[0]


def test_a_changed_package_module_is_measured_for_coverage(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_common, "get_status_aware_diff", lambda *a, **k: [("M", PROBE), ("M", "docs/x.py")])
    assert test_coverage_checker.get_changed_source_files(root=tree) == [tree / PROBE]


def test_an_undeclared_list_stops_the_measurement_by_name(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_common, "get_status_aware_diff", lambda root=None: [("M", "scripts/tool.py")])
    monkeypatch.delenv("_COVERAGE_SUBPROCESS", raising=False)
    monkeypatch.setattr(validate_diff_coverage, "_change_is_readable", lambda: True)
    (tree / "pyproject.toml").write_text("[tool.pytest.ini_options]\ntestpaths = ['tests']\n", encoding="utf-8")
    with pytest.raises(SourceRootsError, match=r"\[tool\.mypy\] files is not declared"):
        validate_diff_coverage.measure_changed_files(tests_failed=False)


def test_a_changed_and_a_new_package_module_are_measured_for_coverage(tree: Path) -> None:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run([*git, *args], cwd=tree, check=True)
    _write(tree, PROBE, (tree / PROBE).read_text(encoding="utf-8") + "\n\nLAST = 1\n")
    _write(tree, f"{PACKAGE}/area/new.py", "NEW = 1\n")
    assert set(test_coverage_checker.get_changed_source_files(root=tree)) == {tree / PROBE, tree / PACKAGE / "area/new.py"}


def test_a_package_module_and_its_imports_are_in_the_graph(tree: Path) -> None:
    _write(tree, "scripts/second.py", "from ontheloop.area import probe\n")
    graph = dependency_graph.build_graph(tree)
    for edge in (
        ("scripts.user", "ontheloop.area.probe"),
        ("scripts.second", "ontheloop.area.probe"),
        ("ontheloop.area.probe", "scripts.tool"),
    ):
        assert graph.has_edge(*edge), edge


def test_glob_closure_names_the_package_file(tree: Path) -> None:
    assert validate_pre_glob_closure._module_to_repo_path("ontheloop.area.probe", tree) == PROBE


def test_vendor_graph_sees_a_package_module(tree: Path) -> None:
    _write(tree, f"{PACKAGE}/area/vendor.py", "import yaml\n")
    found, errors = validate_vendor_sdk_boundary._graph(tree, ["scripts", "ontheloop"])
    assert found and not errors
    assert found["external"]["yaml"] == ["ontheloop.area.vendor"]


def test_import_contracts_refuse_a_root_the_graph_would_read_as_empty(tree: Path) -> None:
    (tree / PACKAGE / "__init__.py").unlink()
    passed, output = import_governance.run_import_contracts()
    assert not passed and PACKAGE in output


@pytest.mark.parametrize("change", ["A", "M", "D"])
def test_a_distribution_file_selects_the_tests_that_name_its_folder(tree: Path, change: str) -> None:
    _write(tree, "packages/ontheloop-py/pyproject.toml", '[project]\nname = "ontheloop"\n')
    _write(tree, "tests/release/test_wheel.py", 'FOLDER = "packages/ontheloop-py"\n\n\ndef test_w():\n    assert FOLDER\n')
    result = affected_tests.derive_affected_tests([(change, "packages/ontheloop-py/LICENSE")], repo_root=tree)
    assert "tests/release/test_wheel.py" in result["selected"]


@pytest.mark.parametrize("root", require_source_roots(_common.ROOT), ids=lambda r: r.name)
def test_every_declared_root_is_seen_live(root: SourceRoot) -> None:
    init = f"{root.directory}/__init__.py"
    assert (_common.ROOT / init).is_file()
    assert path_to_module(init, (root,)) == root.name
    assert "/" not in root.directory or f"{root.base}/**" in _schema.PACKAGE_GLOBS
    assert init.startswith(_scaffolding._LINT_TARGETS)
    assert root.name in dependency_graph.build_graph(_common.ROOT)
    assert test_coverage_checker.get_changed_source_files([f"{root.directory}/probe.py"], root=_common.ROOT) == []


def test_a_package_module_has_one_import_name_in_a_fresh_interpreter() -> None:
    from scripts.checks._source_roots import import_env

    roots = require_source_roots(_common.ROOT)
    code = "import ontheloop; print(ontheloop.__file__)"
    env = import_env(_common.ROOT, roots, "PYTHONPATH")
    done = subprocess.run([_common.PYTHON, "-c", code], env=env, capture_output=True, encoding="utf-8", cwd=_common.ROOT)
    assert done.stdout.strip().endswith(f"{PACKAGE}/__init__.py")


def _modules(directory: str) -> list[Path]:
    skipped = {"__init__.py", "conftest.py"}
    return [p for p in sorted((_common.ROOT / directory).rglob("*.py")) if p.name not in skipped]


def test_package_entry_modules_map_to_their_existing_tests() -> None:
    nested = [m for r in require_source_roots(_common.ROOT) if r.base != "." for m in _modules(r.directory)]
    assert {m.name for m in nested} >= {"cli.py", "__main__.py"}
    assert [m for m in nested if not test_coverage_checker.check_test_file_exists(m)[0]] == []
    homes = [test_coverage_checker.map_source_to_test(m) for m in nested]
    taken = {test_coverage_checker.map_source_to_test(m) for top in ("scripts", "src") for m in _modules(top)}
    assert not taken & set(homes)


def test_a_moved_module_keeps_its_existing_test_home() -> None:
    moved = 0
    for top in ("scripts", "src"):
        for module in _modules(top):
            home = test_coverage_checker.map_source_to_test(module)
            if home is None or not home.exists():
                continue
            at_package = _common.ROOT / PACKAGE / module.relative_to(_common.ROOT / top)
            assert test_coverage_checker.map_source_to_test(at_package) == home, module
            moved += 1
    assert moved
