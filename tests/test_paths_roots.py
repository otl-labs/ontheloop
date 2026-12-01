"""Mirror tests for scripts.paths.roots (rec-5824): precedence, markers, loud failure, override point."""

from __future__ import annotations

import ast
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import scripts.paths as paths_pkg
from scripts.paths import (
    ENV_VAR,
    LEGACY_LAYOUT_MARKER,
    ProjectRootNotFound,
    current,
    resolve,
    roots,
    use_project,
)
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import make_fixture_project, project_file_rel

REPO = Path(__file__).resolve().parents[1]


def _legacy(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    marker = root / LEGACY_LAYOUT_MARKER
    marker.parent.mkdir(parents=True)
    marker.write_text("x: 1\n", encoding="utf-8")
    return root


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
        resolve(env={}, cwd=start, release_root=REPO)
    text = str(err.value)
    assert str(start.resolve()) in text and project_file_rel() in text and LEGACY_LAYOUT_MARKER in text


def test_explicit_root_without_marker_fails(tmp_path: Path) -> None:
    with pytest.raises(ProjectRootNotFound):
        resolve(tmp_path, env={})
    with pytest.raises(ProjectRootNotFound):
        resolve(env={ENV_VAR: str(tmp_path)})


def test_settings_marker_beats_legacy_marker(tmp_path: Path) -> None:
    both = make_fixture_project(tmp_path / "both")
    legacy = both / LEGACY_LAYOUT_MARKER
    legacy.parent.mkdir(parents=True)
    legacy.write_text("x: 1\n", encoding="utf-8")
    assert resolve(env={}, cwd=both).source == "marker"
    outer = _legacy(tmp_path, "outer")
    inner = make_fixture_project(outer / "inner")
    assert resolve(env={}, cwd=inner).project_root == inner.resolve()
    only = _legacy(tmp_path, "only")
    assert resolve(env={}, cwd=only).source == "legacy_layout"


def test_marker_inside_python_package_is_skipped(tmp_path: Path) -> None:
    root = make_fixture_project(tmp_path / "pkg")
    (root / project_file_rel()).parent.joinpath("__init__.py").write_text("", encoding="utf-8")
    with pytest.raises(ProjectRootNotFound):
        resolve(env={}, cwd=root, release_root=REPO)


def test_malformed_files_key_fails_at_call_time(tmp_path: Path) -> None:
    release = tmp_path / "rel"
    contract = release / roots.CONTRACT_REL
    contract.parent.mkdir(parents=True)
    contract.write_text("files: {project_file: 3}\n", encoding="utf-8")
    with pytest.raises(ProjectRootNotFound, match="files.project_file"):
        resolve(env={}, cwd=tmp_path, release_root=release)
    empty = tmp_path / "rel2"
    with pytest.raises(ProjectRootNotFound, match="cannot read"):
        resolve(env={}, cwd=tmp_path, release_root=empty)


def test_runtime_root_follows_files_local_root(tmp_path: Path) -> None:
    release = tmp_path / "rel"
    contract = release / roots.CONTRACT_REL
    contract.parent.mkdir(parents=True)
    contract.write_text("files: {project_file: proj/settings.yaml, local_root: .state/}\n", encoding="utf-8")
    project = tmp_path / "p"
    (project / "proj").mkdir(parents=True)
    (project / "proj" / "settings.yaml").write_text("a: 1\n", encoding="utf-8")
    got = resolve(project, env={}, release_root=release)
    assert got.runtime_root == project.resolve() / ".state" and got.release_root == release


def test_real_tree_resolves_legacy_layout() -> None:
    top = resolve(cwd=REPO)
    assert top.project_root == REPO and top.source == "legacy_layout"
    assert resolve(cwd=REPO / "scripts" / "checks").project_root == REPO
    assert top.runtime_root == REPO / roots._files(REPO).local_root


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
        "ENV_VAR",
        "LEGACY_LAYOUT_MARKER",
        "ProjectPaths",
        "ProjectRootNotFound",
        "current",
        "resolve",
        "use_project",
    }
