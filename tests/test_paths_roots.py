"""Mirror tests for ontheloop.paths.roots (rec-5824): precedence, markers, loud failure, override point."""

from __future__ import annotations

import ast
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import ontheloop.paths as paths_pkg
from ontheloop.paths import (
    ENV_VAR,
    ProjectRootNotFound,
    current,
    resolve,
    roots,
    use_project,
)
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import make_fixture_project, project_file_rel

_OTHER_FILES = "files: {project_file: proj/settings.yaml, local_root: .state/}\ncontracts: docs/contracts\n"
REPO = Path(__file__).resolve().parents[1]


def test_argument_beats_env_beats_walk_up(tmp_path: Path) -> None:
    arg, env_root, walk = (make_fixture_project(tmp_path / n) for n in ("a", "e", "w"))
    sub = walk / "deep" / "er"
    sub.mkdir(parents=True)
    env = {ENV_VAR: str(env_root)}
    assert resolve(arg, env=env, cwd=sub).project_root == arg.resolve()
    assert resolve(arg, env=env, cwd=sub).source == "argument"
    assert resolve(env=env, cwd=sub).project_root == env_root.resolve()
    assert resolve(env=env, cwd=sub).source == "env"
    found = resolve(env={}, cwd=sub)
    assert found.project_root == walk.resolve() and found.source == "marker"


def test_walk_up_finds_fixture_project_from_subdirectory(tmp_path: Path) -> None:
    root = make_fixture_project(tmp_path)
    sub = root / "a" / "b"
    sub.mkdir(parents=True)
    other = tmp_path / "unrelated"
    other.mkdir()
    assert resolve(env={}, cwd=sub).project_root == root.resolve()
    assert resolve(root, env={}, cwd=other).project_root == root.resolve()


def test_fixture_project_resolves_by_walk_up(fixture_project: Path) -> None:
    assert current().project_root == fixture_project.resolve()
    sub = fixture_project / "x"
    sub.mkdir()
    assert resolve(env={}, cwd=sub).project_root == fixture_project.resolve()


def test_no_marker_fails_loudly(tmp_path: Path) -> None:
    start = tmp_path / "empty"
    start.mkdir()
    with pytest.raises(ProjectRootNotFound) as err:
        resolve(env={}, cwd=start)
    text = str(err.value)
    assert str(start.resolve()) in text and project_file_rel() in text and ENV_VAR in text


def test_explicit_root_without_marker_fails(tmp_path: Path) -> None:
    with pytest.raises(ProjectRootNotFound):
        resolve(tmp_path, env={})
    with pytest.raises(ProjectRootNotFound):
        resolve(env={ENV_VAR: str(tmp_path)})


def test_source_contract_alone_is_not_a_project(tmp_path: Path) -> None:
    only = tmp_path / "only"
    contract = only / roots.CONTRACT_REL
    contract.parent.mkdir(parents=True)
    contract.write_text("x: 1\n", encoding="utf-8")
    with pytest.raises(ProjectRootNotFound):
        resolve(env={}, cwd=only)
    with pytest.raises(ProjectRootNotFound):
        resolve(only, env={})


def test_nearest_settings_file_wins(tmp_path: Path) -> None:
    outer = make_fixture_project(tmp_path / "outer")
    inner = make_fixture_project(outer / "inner")
    assert resolve(env={}, cwd=inner).project_root == inner.resolve()
    assert resolve(env={}, cwd=outer).project_root == outer.resolve()


def test_marker_inside_python_package_is_skipped(tmp_path: Path) -> None:
    root = make_fixture_project(tmp_path / "pkg")
    (root / project_file_rel()).parent.joinpath("__init__.py").write_text("", encoding="utf-8")
    with pytest.raises(ProjectRootNotFound):
        resolve(env={}, cwd=root)


def test_malformed_files_key_fails_at_call_time(tmp_path: Path) -> None:
    tables = tmp_path / "tables"
    tables.mkdir()
    (tables / "files.yaml").write_text("files: {project_file: 3}\n", encoding="utf-8")
    with pytest.raises(ProjectRootNotFound, match="files.project_file"):
        resolve(env={}, cwd=tmp_path, tables=tables)
    with pytest.raises(ProjectRootNotFound, match="cannot read"):
        resolve(env={}, cwd=tmp_path, tables=tmp_path / "absent")


def test_runtime_root_follows_files_local_root(tmp_path: Path) -> None:
    tables = tmp_path / "tables"
    tables.mkdir()
    (tables / "files.yaml").write_text(_OTHER_FILES, encoding="utf-8")
    project = tmp_path / "p"
    (project / "proj").mkdir(parents=True)
    (project / "proj" / "settings.yaml").write_text("a: 1\n", encoding="utf-8")
    got = resolve(project, env={}, release_root=tmp_path / "rel", tables=tables)
    assert got.runtime_root == project.resolve() / ".state" and got.release_root == tmp_path / "rel"


def test_project_accessor_reads_tracked_ontheloop_root() -> None:
    files = roots.files()
    top = resolve(env={}, cwd=REPO)
    assert top.project_root == REPO and top.source == "marker"
    assert top.project_file == REPO / files.project_file and top.project_file.is_file()
    assert top.instance_root == top.project_file.parent == REPO / "ontheloop"
    assert top.runtime_root == REPO / files.local_root and top.runtime_root.parent == top.instance_root
    assert resolve(env={}, cwd=REPO / "scripts" / "checks").project_root == REPO


def test_instance_root_follows_files_project_file(tmp_path: Path) -> None:
    tables = tmp_path / "tables"
    tables.mkdir()
    (tables / "files.yaml").write_text(_OTHER_FILES, encoding="utf-8")
    project = tmp_path / "p"
    (project / "proj").mkdir(parents=True)
    (project / "proj" / "settings.yaml").write_text("a: 1\n", encoding="utf-8")
    got = resolve(project, env={}, release_root=tmp_path / "rel", tables=tables)
    assert got.project_file == project.resolve() / "proj" / "settings.yaml"
    assert got.instance_root == project.resolve() / "proj"


def test_use_project_nests_and_restores(tmp_path: Path) -> None:
    one = make_fixture_project(tmp_path / "one")
    two = make_fixture_project(tmp_path / "two")
    before = current().project_root
    with use_project(one):
        assert current().project_root == one.resolve()
        with use_project(two):
            assert current().project_root == two.resolve()
        assert current().project_root == one.resolve()
    assert current().project_root == before


def test_current_reads_the_given_environment_and_use_project_wins(tmp_path: Path) -> None:
    one, two = make_fixture_project(tmp_path / "one"), make_fixture_project(tmp_path / "two")
    env = {ENV_VAR: str(two)}
    assert current(env=env).project_root == two.resolve()
    with use_project(one):
        assert current(env=env).project_root == one.resolve()


def test_use_project_override_does_not_reach_new_threads(tmp_path: Path) -> None:
    one = make_fixture_project(tmp_path / "one")
    seen: list[Path] = []
    with use_project(one):
        thread = threading.Thread(target=lambda: seen.append(current().project_root))
        thread.start()
        thread.join()
    assert seen and seen[0] != one.resolve()


def test_importing_the_package_never_raises() -> None:
    code = "import scripts.paths; import os; os.chdir('/'); print('IMPORT_OK')"
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, encoding="utf-8")
    assert "IMPORT_OK" in out.stdout, out.stderr


def test_imports_nothing_first_party() -> None:
    tree = ast.parse(Path(roots.__file__).read_text(encoding="utf-8"))
    mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not [m for m in mods if m.split(".")[0] in {"scripts", "src", "tests"}]
    assert set(paths_pkg.__all__) == {
        "BadContractName",
        "CONTRACTS_REL",
        "ENV_VAR",
        "PathRoleError",
        "ProjectPaths",
        "ProjectRootNotFound",
        "ReleaseFilesNotInstalled",
        "Role",
        "UnknownRole",
        "contract",
        "contract_rel",
        "contract_schema",
        "contracts_dir",
        "current",
        "release_root",
        "resolve",
        "role",
        "role_rel",
        "role_table",
        "use_project",
    }


def test_contract_rel_unchanged() -> None:
    assert roots.CONTRACT_REL == "docs/contracts/project-configuration.yaml"
    assert roots.CONTRACTS_REL == "docs/contracts"
    assert roots.FILES_REL == "packages/ontheloop-py/src/ontheloop/paths/files.yaml" and (REPO / roots.FILES_REL).is_file()


def test_release_root_needs_no_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    expected = resolve(env={}, cwd=REPO).release_root

    def refuse(*args: object, **kwargs: object) -> None:
        raise ProjectRootNotFound("no project")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(roots, "resolve", refuse)
    monkeypatch.setattr(roots, "files", refuse)
    assert paths_pkg.release_root() == expected


def test_an_installed_package_has_no_release_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roots, "__file__", str(tmp_path / "site-packages/ontheloop/paths/roots.py"))
    assert roots._checkout() is None
    monkeypatch.setattr(roots, "_CHECKOUT", None)
    paths = resolve(REPO, env={})
    assert paths.release_root is None
    asks = (paths_pkg.release_root, lambda: paths_pkg.release_root(paths), lambda: paths_pkg.contract_schema("a", paths))
    for ask in asks:
        with pytest.raises(paths_pkg.ReleaseFilesNotInstalled, match="checkout of the repository"):
            ask()


def test_the_contracts_folder_comes_from_the_table_and_no_other_name_does() -> None:
    assert paths_pkg.CONTRACTS_REL == roots.files().contracts == "docs/contracts"
    for module in (paths_pkg, roots, paths_pkg.contracts, paths_pkg.roles):
        assert module.CONTRACTS_REL == "docs/contracts"
        with pytest.raises(AttributeError, match="no attribute 'CONTRACT_DIR'"):
            module.CONTRACT_DIR
# timing trial, never merged
