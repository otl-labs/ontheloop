"""The ontheloop distribution builds, installs into a clean environment and holds only what may ship (rec-6812)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
import zipfile
from email.message import Message
from email.parser import Parser
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from scripts.checks._common import ROOT
from scripts.checks.contracts import release_table
from scripts.release import distribution

# Spelled out: a change under this folder selects this test only if the test holds the folder as one string (rec-6814).
_PYPROJECT = tomllib.loads((ROOT / "packages/ontheloop-py" / "pyproject.toml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    return distribution.build(tmp_path_factory.mktemp("dist"))


@pytest.fixture(scope="module")
def metadata(built: tuple[Path, Path]) -> Message:
    with zipfile.ZipFile(built[0]) as archive:
        (name,) = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        return Parser().parsestr(archive.read(name).decode("utf-8"))


def _run(*command: str | Path, cwd: Path) -> str:
    # A range leg puts the package source on PYTHONPATH, which would answer in place of the installed wheel.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    result = subprocess.run([str(c) for c in command], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def test_installed_wheel_answers_version_outside_the_tree(built: tuple[Path, Path], tmp_path: Path) -> None:
    venv = tmp_path / "venv"
    _run(sys.executable, "-m", "venv", "--without-pip", venv, cwd=tmp_path)
    python = venv / "bin" / "python"
    _run(sys.executable, "-m", "pip", "--python", python, "install", "-q", "--no-index", "--no-deps", built[0], cwd=tmp_path)

    expected = f"otl {_PYPROJECT['project']['version']}"
    assert _run(python, "-I", "-m", "ontheloop", "--version", cwd=tmp_path) == expected
    assert _run(venv / "bin" / "otl", "--version", cwd=tmp_path) == expected
    assert _run(venv / "bin" / "otl", cwd=tmp_path).startswith("usage: otl")
    origin = _run(python, "-I", "-c", "import ontheloop; print(ontheloop.__spec__.origin)", cwd=tmp_path)
    assert Path(origin).is_relative_to(venv)


def test_both_archives_hold_exactly_the_tracked_package(built: tuple[Path, Path]) -> None:
    assert distribution.content_problems(*built) == []
    with zipfile.ZipFile(built[0]) as archive:
        assert "ontheloop/py.typed" in archive.namelist()


def _rewritten(wheel: Path, dest: Path, change: dict[str, bytes | None]) -> Path:
    with zipfile.ZipFile(wheel) as source, zipfile.ZipFile(dest, "w") as target:
        held = {name: source.read(name) for name in source.namelist()} | change
        for name, data in held.items():
            if data is not None:
                target.writestr(name, data)
    return dest


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"scripts/validate.py": b""}, "the wheel holds scripts/validate.py, which is not tracked in the package"),
        ({"ontheloop/py.typed": None}, "the wheel leaves out ontheloop/py.typed"),
        ({"ontheloop/cli.py": b"x = 1\n"}, "the wheel holds ontheloop/cli.py with other content"),
    ],
)
def test_a_wheel_that_differs_from_the_tree_is_named(
    built: tuple[Path, Path], tmp_path: Path, change: dict[str, bytes | None], problem: str
) -> None:
    wheel = _rewritten(built[0], tmp_path / built[0].name, change)
    assert distribution.content_problems(wheel, built[1]) == [problem]


def _project(root: Path, extra: dict[str, str]) -> Path:
    """A repository that holds this one's package folder and classification table, plus extra files."""
    source = {
        p: (ROOT / p).read_text(encoding="utf-8")
        for p in release_table.tracked_paths()
        if p.startswith(distribution.BUILD_ROOT)
    }
    for rel, text in {**source, **extra}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


@pytest.mark.parametrize("name", ["README.md", "setup.cfg", "tests/test_extra.py"])
def test_a_tracked_file_outside_src_is_refused_in_the_sdist(tmp_path: Path, name: str) -> None:
    root = _project(tmp_path / "repo", {distribution.BUILD_ROOT + name: ""})
    manifest = "include README.md setup.cfg tests/test_extra.py\n"
    (root / distribution.BUILD_ROOT / "MANIFEST.in").write_text(manifest, encoding="utf-8")
    table = release_table.loads(yaml.safe_dump({"directories": _DEFAULT}))
    found = distribution.content_problems(*distribution.build(tmp_path / "dist", root), root=root, table=table)
    assert f"the sdist holds {name}; only src/, pyproject.toml and LICENSE may" in found


def test_a_deleted_package_file_stops_the_build_until_it_is_staged(tmp_path: Path) -> None:
    root = _project(tmp_path / "repo", {"other.txt": ""})
    name = distribution.SOURCE + "ontheloop/cli.py"
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    (root / "other.txt").unlink()
    assert name in {distribution.SOURCE + p for p in distribution._tracked(root, distribution.SOURCE)}
    (root / name).unlink()
    with pytest.raises(distribution.BuildFailedError, match=f"not staged: {name};"):
        distribution.build(tmp_path / "dist", root)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    assert name not in {distribution.SOURCE + p for p in distribution._tracked(root, distribution.SOURCE)}


_DATA = distribution.SOURCE + "ontheloop/rules.yaml"
_DEFAULT = {distribution.BUILD_ROOT: "core_engine"}
_OWN_DATA = {f"{distribution.SOURCE}ontheloop/paths/{name}.yaml": "release_schema_defaults" for name in ("files", "roles")}


@pytest.fixture(scope="module")
def with_data(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, tuple[Path, Path]]:
    """A project whose package carries one declared data file, and its built archives."""
    manifest = (ROOT / distribution.BUILD_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    table = "[tool.setuptools.package-data]\n"
    declared = manifest.replace(table, table + 'ontheloop = ["rules.yaml"]\n')
    assert declared != manifest
    top = tmp_path_factory.mktemp("with_data")
    root = _project(top / "repo", {_DATA: "a: 1\n", distribution.BUILD_ROOT + "pyproject.toml": declared})
    return root, distribution.build(top / "dist", root)


@pytest.mark.parametrize(
    ("files", "problem"),
    [
        ({}, f"{_DATA}: a data file needs its own release_schema_defaults row"),
        ({_DATA: "core_engine"}, f"{_DATA}: a data file needs its own release_schema_defaults row"),
        ({_DATA: {"split": ["core_engine", "repository_only"], "rec": "rec-1"}}, f"{_DATA} split:core_engine+repository_only"),
        ({_DATA: {"repository_only": "one_off", "why": "x"}}, f"{_DATA} repository_only: only a file"),
        ({_DATA: "release_schema_defaults"}, None),
    ],
)
def test_a_data_file_ships_only_with_its_own_row(
    with_data: tuple[Path, tuple[Path, Path]], files: dict, problem: str | None
) -> None:
    root, archives = with_data
    table = release_table.loads(yaml.safe_dump({"directories": _DEFAULT, "files": {**_OWN_DATA, **files}}))
    found = distribution.content_problems(*archives, root=root, table=table)
    assert len(found) == (problem is not None)
    assert all(f.startswith(str(problem)) for f in found)


def test_an_undeclared_data_file_is_reported_missing(tmp_path: Path) -> None:
    root = _project(tmp_path / "repo", {_DATA: "a: 1\n"})
    table = release_table.loads(
        yaml.safe_dump({"directories": _DEFAULT, "files": {**_OWN_DATA, _DATA: "release_schema_defaults"}})
    )
    found = distribution.content_problems(*distribution.build(tmp_path / "dist", root), root=root, table=table)
    assert found == ["the wheel leaves out ontheloop/rules.yaml", "the sdist leaves out src/ontheloop/rules.yaml"]


def test_a_refused_build_reports_the_backend_output(tmp_path: Path) -> None:
    root = _project(tmp_path / "repo", {distribution.BUILD_ROOT + "pyproject.toml": "[project]\nname = 1\n"})
    with pytest.raises(distribution.BuildFailedError, match="invalid pyproject.toml config"):
        distribution.build(tmp_path / "dist", root)


def test_the_build_backend_is_one_exact_version() -> None:
    needs = [Requirement(line) for line in _PYPROJECT["build-system"]["requires"]]
    assert [(need.name, [spec.operator for spec in need.specifier]) for need in needs] == [("setuptools", ["=="])]


def test_a_build_uses_the_environments_backend_whatever_the_pin(tmp_path: Path) -> None:
    manifest = (ROOT / distribution.BUILD_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    other = re.sub(r"setuptools==[\d.]+", "setuptools==77.0.1", manifest)
    assert other != manifest
    root = _project(tmp_path / "repo", {distribution.BUILD_ROOT + "pyproject.toml": other})
    assert all(archive.is_file() for archive in distribution.build(tmp_path / "dist", root))


def _pins(name: str) -> dict[str, str]:
    text = (ROOT / name).read_text(encoding="utf-8")
    return {canonicalize_name(m[1]): m[2] for m in re.finditer(r"^([A-Za-z0-9._-]+)==([^\s;]+)", text, re.M)}


def test_core_needs_no_vendor_sdk_and_the_extras_match_this_repository(metadata: Message) -> None:
    assert set(metadata.get_all("Provides-Extra", [])) == {"aws", "github"}
    families = yaml.safe_load((ROOT / "docs/contracts/import-boundary.yaml").read_text(encoding="utf-8"))["vendor_families"]
    sdks = {canonicalize_name(name) for names in families.values() for name in names}
    needs = [Requirement(line) for line in metadata.get_all("Requires-Dist", [])]
    core = {canonicalize_name(r.name) for r in needs if r.marker is None or r.marker.evaluate({"extra": ""})}
    assert not core & sdks
    aws = {canonicalize_name(r.name): r for r in needs if r.marker is not None and r.marker.evaluate({"extra": "aws"})}
    assert set(families["aws"]) & set(aws)
    pinned = _pins("requirements.txt")
    assert all(aws[name].specifier.contains(pinned[name]) for name in aws.keys() - core)


def test_the_development_group_is_what_this_repository_installs() -> None:
    group = {canonicalize_name(name) for name in _PYPROJECT["dependency-groups"]["dev"]}
    assert group and group <= _pins("requirements-dev.txt").keys()
