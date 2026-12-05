"""Mirror tests for scripts/paths/contracts.py (rec-5941)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

import scripts.paths as facade
from scripts.paths import (
    BadContractName,
    ProjectRootNotFound,
    contract,
    contract_rel,
    contract_schema,
    contracts_dir,
    release_root,
    resolve,
)
from scripts.paths import contracts as module
from scripts.paths.roots import CONTRACTS_REL
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import make_fixture_project

_PATHS = Path(__file__).resolve().parents[1] / "scripts/paths"


def test_contract_resolves_under_fixture_project_root(fixture_project: Path, tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(tmp_path)
    assert contract("ports.yaml") == fixture_project / "docs/contracts/ports.yaml"
    assert contract("personas/plan_critic.yaml") == fixture_project / "docs/contracts/personas/plan_critic.yaml"
    assert contracts_dir() == fixture_project / "docs/contracts"


def test_contract_schema_reads_release_root(tmp_path: Path) -> None:
    release = tmp_path / "release"
    (release / CONTRACTS_REL).mkdir(parents=True)
    (release / CONTRACTS_REL / "project-configuration.yaml").write_text(
        "files: {project_file: proj/s.yaml, local_root: .state/}\n", encoding="utf-8"
    )
    project = tmp_path / "p"
    (project / "proj").mkdir(parents=True)
    (project / "proj/s.yaml").write_text("a: 1\n", encoding="utf-8")
    paths = resolve(project, env={}, release_root=release)
    assert contract_schema("ports.yaml", paths) == release / "docs/contracts/ports.yaml"
    assert contract("ports.yaml", paths) == project.resolve() / "docs/contracts/ports.yaml"


@pytest.mark.parametrize("name", ["/abs.yaml", "../x.yaml", "a//b.yaml", "a\\b.yaml", "C:/x.yaml", "D:x.yaml", "dir/", ""])
def test_bad_contract_name_refused(name: str, fixture_project: Path) -> None:
    with pytest.raises(BadContractName, match="contract name"):
        contract(name)
    with pytest.raises(BadContractName):
        contract_schema(name)


_BAD_NAMES = ["/abs.yaml", "../x.yaml", "a//b.yaml", "a\\b.yaml", "C:/x.yaml", "D:x.yaml", "dir/", ""]


def test_contract_rel_is_contracts_relative() -> None:
    assert contract_rel("ports.yaml") == "docs/contracts/ports.yaml"
    assert contract_rel("personas/plan_critic.yaml") == "docs/contracts/personas/plan_critic.yaml"


@pytest.mark.parametrize("name", _BAD_NAMES)
def test_contract_rel_refuses_bad_names(name: str) -> None:
    with pytest.raises(BadContractName, match="contract name"):
        contract_rel(name)


def test_contract_schema_needs_no_project(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def refuse(*args: object, **kwargs: object) -> None:
        raise ProjectRootNotFound("no project")

    monkeypatch.setattr("scripts.paths.roots.resolve", refuse)
    monkeypatch.chdir(tmp_path)
    assert contract_schema("ports.yaml") == release_root() / "docs/contracts/ports.yaml"
    with pytest.raises(ProjectRootNotFound):
        contract("ports.yaml")


def test_imports_only_stdlib_yaml_and_paths() -> None:
    tree = ast.parse((_PATHS / "contracts.py").read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    assert all(m.split(".")[0] in sys.stdlib_module_names or m.startswith("scripts.paths") for m in modules), modules


def test_facade_exports_contract() -> None:
    for name in ("BadContractName", "contract", "contract_schema", "contracts_dir", "CONTRACTS_REL"):
        assert name in facade.__all__ and hasattr(facade, name)
    assert facade.contract is module.contract


def test_contract_schema_is_traversable(tmp_path: Path) -> None:
    project = make_fixture_project(tmp_path)
    got = contract_schema("x.yaml", resolve(project))
    for attr in ("read_text", "joinpath", "is_file", "iterdir"):
        assert callable(getattr(got, attr))


def test_resolver_quotes_one_contracts_location() -> None:
    found: list[tuple[str, str]] = []
    for path in sorted(_PATHS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {
            id(n.body[0].value)
            for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef))
            and n.body
            and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                if node.value == "docs/contracts" or node.value.startswith("docs/contracts/"):
                    found.append((path.name, node.value))
    assert found == [("roots.py", "docs/contracts")]
