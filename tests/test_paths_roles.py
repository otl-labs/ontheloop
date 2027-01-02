"""Mirror tests for packages/ontheloop-py/src/ontheloop/paths/roles.py (rec-5908)."""

from __future__ import annotations

import ast
import shutil
import sys
from pathlib import Path, PurePosixPath

import pytest
import yaml

from ontheloop.paths import PathRoleError, UnknownRole, resolve, role, role_rel, role_table
from ontheloop.paths.roles import (
    DIRECTORY_ROOTS,
    FORMER_TABLE,
    PROJECT_ROLES,
    ROLES_REL,
    load_roles,
    parse_project_roles,
    parse_roles,
    project_roles_rel,
    reset_cache,
    shipped_roles,
    table_from,
    table_rels,
)
from ontheloop.paths.roots import FILES_REL, files
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import make_fixture_project

_REPO = Path(__file__).resolve().parents[1]
_VALID = "roots: {project: project_root}\nroles:\n  a: {root: project, path: docs/a.md, required: true}\n"


def test_role_resolves_under_fixture_project_root(fixture_project: Path) -> None:
    assert role("plans") == fixture_project / "docs/plans/"
    assert role("decisions") == fixture_project / "docs/DECISIONS.md"


def test_unknown_role_fails_loudly(fixture_project: Path) -> None:
    with pytest.raises(UnknownRole) as err:
        role("no_such_role")
    text = str(err.value)
    assert ROLES_REL in text
    assert text.endswith("known roles: " + ", ".join(sorted(role_table())))


def test_each_root_joins_its_path(tmp_path: Path) -> None:
    tables = tmp_path / "tables"
    tables.mkdir()
    shutil.copy(_REPO / FILES_REL, tables / "files.yaml")
    (tables / "roles.yaml").write_text(
        "roots: {p: project_root, i: instance_root, r: runtime_root, rel: release_root}\nroles:\n"
        "  r_i: {root: i, path: x/i.md, required: false}\n  r_p: {root: p, path: x/p.md, required: false}\n"
        "  r_r: {root: r, path: x/r.md, required: false}\n  r_rel: {root: rel, path: x/rel.md, required: false}\n",
        encoding="utf-8",
    )
    project = make_fixture_project(tmp_path)
    paths = resolve(project, release_root=tmp_path / "release", tables=tables)
    assert role("r_p", paths) == paths.project_root / "x/p.md"
    assert role("r_i", paths) == paths.instance_root / "x/i.md"
    assert role("r_r", paths) == paths.runtime_root / "x/r.md"
    assert role("r_rel", paths) == paths.release_root / "x/rel.md"
    assert set(role_table(paths)) == {"r_i", "r_p", "r_r", "r_rel"}


_ROW = "  a: {root: project, path: docs/a.md, required: true}\n"


def _table(roots: str = "{project: project_root}", rows: str = _ROW) -> str:
    return f"roots: {roots}\nroles:\n{rows}"


@pytest.mark.parametrize(
    "text",
    [
        _table(rows=_ROW + _ROW),
        "roots: {project: project_root}\n",
        "roots: {project: project_root}\nroles: [a]\n",
        _table(rows="  a: nope\n"),
        _table(rows="  a: {root: other, path: docs/a.md, required: true}\n"),
        _table(roots="{project: source}"),
        _table(roots="{project: project_file}"),
        _table(roots="{project: not_a_field}"),
        _table(rows="  a: {root: project, path: docs/a.md, required: true, extra: 1}\n"),
        _table(rows="  a: {root: project, path: docs/a.md, required: 1}\n"),
        _table(rows="  a: {root: project, path: 5, required: true}\n"),
        _table(rows="  a: {root: project, path: /abs, required: true}\n"),
        _table(rows="  a: {root: project, path: docs/../a, required: true}\n"),
        _table(rows="  a: {root: project, path: ./a, required: true}\n"),
        _table(rows="  a: {root: project, path: docs//a, required: true}\n"),
        _table(rows="  a: {root: project, path: 'docs\\\\a', required: true}\n"),
        _table(rows="  Bad: {root: project, path: a, required: true}\n"),
        _table(rows="  1: {root: project, path: a, required: true}\n"),
        _table(rows="  true: {root: project, path: a, required: true}\n"),
        "roots: {1: project_root}\nroles: {}\n",
        "roots: {project: project_root}\nroles:\n  a: {root: 1, path: a, required: true}\n",
        "- a list\n",
    ],
)
def test_malformed_table_refused(text: str) -> None:
    with pytest.raises(PathRoleError):
        parse_roles(text, "label")


def test_valid_table_parses() -> None:
    table = parse_roles(_VALID, "label")
    assert table.roles["a"].path == "docs/a.md"
    assert table.roots["project"] == "project_root"
    assert DIRECTORY_ROOTS >= set(table.roots.values())


def test_imports_nothing_first_party_but_roots() -> None:
    tree = ast.parse(
        (Path(__file__).resolve().parents[1] / "packages/ontheloop-py/src/ontheloop/paths/roles.py").read_text(
            encoding="utf-8"
        )
    )
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module if node.module.startswith("ontheloop") else node.module.split(".")[0])
    first_party = {m for m in modules if m.split(".")[0] in {"ontheloop", "scripts", "src", "tests"}}
    assert first_party == {"ontheloop.paths.roots"}
    assert all(m in sys.stdlib_module_names or m in {"yaml", "ontheloop.paths.roots"} for m in modules)


def test_seed_roles_present(fixture_project: Path) -> None:
    table = role_table()
    expected = {
        "decisions": "docs/DECISIONS.md",
        "decisions_archive": "docs/DECISIONS_ARCHIVE.md",
        "decisions_index": "docs/decisions-index.json",
        "plans": "docs/plans/",
        "post_merge_proof_contract": "docs/contracts/post-merge-proof.yaml",
        "roadmap": "docs/ROADMAP-PLATFORM.yaml",
        "roadmap_archive": "docs/ROADMAP-PLATFORM-ARCHIVE.yaml",
    }
    for name, path in expected.items():
        assert table[name].path == path
    load_roles.cache_clear()


def test_roots_not_a_mapping_refused() -> None:
    with pytest.raises(PathRoleError, match="roots must be a mapping"):
        parse_roles("roots: [a]\nroles: {}\n", "label")


def test_unreadable_table_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(PathRoleError, match="cannot read the role table"):
        shipped_roles(tmp_path)


_TWO = "  a: {root: %s, path: %s, required: true}\n  b: {root: %s, path: %s, required: true}\n"


@pytest.mark.parametrize(
    "roots, rows",
    [
        ("{p: project_root}", _TWO % ("p", "docs/x.md", "p", "docs/x.md")),
        ("{p: project_root}", _TWO % ("p", "docs/x/", "p", "docs/x")),
        ("{p: project_root, q: project_root}", _TWO % ("p", "docs/x.md", "q", "docs/x.md")),
        ("{p: project_root}", _TWO % ("p", "docs/Plans/", "p", "docs/plans/")),
    ],
)
def test_duplicate_target_refused(roots: str, rows: str) -> None:
    with pytest.raises(PathRoleError, match="name one target"):
        parse_roles(_table(roots=roots, rows=rows), "label")


def test_distinct_roots_may_share_a_path() -> None:
    rows = _TWO % ("p", "docs/x.md", "i", "docs/x.md")
    table = parse_roles(_table(roots="{p: project_root, i: instance_root}", rows=rows), "label")
    assert set(table.roles) == {"a", "b"}


def test_cache_reset_rereads_table(tmp_path: Path) -> None:
    table = tmp_path / "roles.yaml"
    table.write_text(_VALID, encoding="utf-8")
    try:
        assert set(load_roles(tmp_path, tmp_path / "instance").roles) == {"a"}
        table.write_text(_VALID + "  b: {root: project, path: docs/b.md, required: true}\n", encoding="utf-8")
        assert set(load_roles(tmp_path, tmp_path / "instance").roles) == {"a"}
        reset_cache()
        assert set(load_roles(tmp_path, tmp_path / "instance").roles) == {"a", "b"}
    finally:
        reset_cache()


def test_cache_reset_rereads_the_files_table(tmp_path: Path) -> None:
    table = tmp_path / "files.yaml"
    body = "files: {{project_file: {0}/project.yaml, local_root: {0}/.local/}}\ncontracts: docs/contracts\n"
    table.write_text(body.format("a"), encoding="utf-8")
    try:
        assert files(tmp_path).project_file == "a/project.yaml"
        table.write_text(body.format("b"), encoding="utf-8")
        assert files(tmp_path).project_file == "a/project.yaml"
        reset_cache()
        assert files(tmp_path).project_file == "b/project.yaml"
    finally:
        reset_cache()


def test_a_batch_reader_fetches_each_table_that_table_from_may_read() -> None:
    asked: list[str] = []
    assert table_from(lambda rel: asked.append(rel), "ontheloop/", "ref") is None
    assert table_rels("ontheloop/") == (*asked, project_roles_rel("ontheloop/"))
    assert asked == [ROLES_REL, FORMER_TABLE]


@pytest.mark.parametrize("path", ["C:/x", "D:x.yaml"])
def test_drive_letter_path_refused(path: str) -> None:
    with pytest.raises(PathRoleError):
        parse_roles(_table(rows=f"  a: {{root: project, path: '{path}', required: true}}\n"), "label")


def test_roles_rel_unchanged() -> None:
    assert ROLES_REL == "packages/ontheloop-py/src/ontheloop/paths/roles.yaml" and PROJECT_ROLES == "paths/roles.yaml"


_REL_TABLE = (
    "roots: {p: project_root, i: instance_root, r: runtime_root, rel: release_root}\nroles:\n"
    "  p_file: {root: p, path: docs/a.md, required: false}\n  p_dir: {root: p, path: docs/d/, required: false}\n"
    "  i_file: {root: i, path: x/i.md, required: false}\n  i_dir: {root: i, path: x/d/, required: false}\n"
    "  r_run: {root: r, path: x/r.md, required: false}\n  r_rel: {root: rel, path: x/rel.md, required: false}\n"
)


def _tables(tmp_path: Path, project_file: str | None = None) -> Path:
    tables = tmp_path / "tables"
    tables.mkdir()
    body = yaml.safe_load((_REPO / FILES_REL).read_text(encoding="utf-8"))
    if project_file is not None:
        body["files"]["project_file"] = project_file
    (tables / "files.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")
    (tables / "roles.yaml").write_text(_REL_TABLE, encoding="utf-8")
    return tables


@pytest.fixture
def rel_paths(tmp_path: Path):  # type: ignore[no-untyped-def]
    reset_cache()
    yield resolve(make_fixture_project(tmp_path), env={}, tables=_tables(tmp_path))
    reset_cache()


@pytest.mark.parametrize(
    "name, expected",
    [
        ("p_file", "docs/a.md"),
        ("p_dir", "docs/d/"),
        ("i_file", "ontheloop/x/i.md"),
        ("i_dir", "ontheloop/x/d/"),
    ],
)
def test_role_rel_is_project_relative_posix(rel_paths, name: str, expected: str) -> None:  # type: ignore[no-untyped-def]
    result = role_rel(name, rel_paths)
    assert result == expected
    assert "\\" not in result
    assert result == PurePosixPath(result).as_posix() + ("/" if result.endswith("/") else "")


@pytest.mark.parametrize("name, root", [("r_run", "runtime_root"), ("r_rel", "release_root")])
def test_role_rel_refuses_roles_outside_project_root(rel_paths, name: str, root: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(PathRoleError, match=f"{name}.*{root}"):
        role_rel(name, rel_paths)


def test_role_rel_refuses_instance_root_outside_project(tmp_path: Path) -> None:
    reset_cache()
    try:
        tables = _tables(tmp_path, project_file="../outside/settings.yaml")
        project = tmp_path / "project"
        (tmp_path / "outside").mkdir()
        (tmp_path / "outside/settings.yaml").write_text("schema_version: 1\n", encoding="utf-8")
        project.mkdir()
        paths = resolve(project, env={}, tables=tables)
        with pytest.raises(PathRoleError, match="i_file.*instance_root"):
            role_rel("i_file", paths)
        assert role_rel("p_file", paths) == "docs/a.md"
    finally:
        reset_cache()


def test_role_rel_unknown_role_raises(rel_paths) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(UnknownRole):
        role_rel("nope", rel_paths)


def test_role_rel_live_plans_role(fixture_project: Path) -> None:
    assert role_rel("plans") == "docs/plans/"


def test_sa19_ties_the_relative_accessors() -> None:
    rows = yaml.safe_load((_REPO / "docs/contracts/structural-assumptions.yaml").read_text(encoding="utf-8"))
    found = [r for r in rows["structural_assumptions"] if r["id"] == "SA-19"]
    assert len(found) == 1
    assert found[0]["location"] == "packages/ontheloop-py/src/ontheloop/paths/roles.py"
    assert found[0]["owning_item"] == "T4.40:c31"
    assert "role_rel" in found[0]["assumption"] and "contract_rel" in found[0]["assumption"]
    assert "SA-19" in (role_rel.__doc__ or "")


def _own(tmp_path: Path, rows: str) -> Path:
    path = tmp_path / PROJECT_ROLES
    path.parent.mkdir(parents=True)
    path.write_text(f"roles:\n{rows}", encoding="utf-8")
    return path


def test_project_table_adds_roles_to_the_shipped_ones(fixture_project: Path) -> None:
    reset_cache()
    try:
        _own(fixture_project / "ontheloop", "  widgets: {root: instance, path: widgets/, required: false}\n")
        assert role("widgets") == fixture_project / "ontheloop/widgets"
        assert role_rel("widgets") == "ontheloop/widgets/" and role("plans") == fixture_project / "docs/plans"
    finally:
        reset_cache()


def test_project_table_path_follows_the_instance_root() -> None:
    assert project_roles_rel("ontheloop") == "ontheloop/paths/roles.yaml" and project_roles_rel("") == PROJECT_ROLES


def test_absent_project_table_leaves_the_shipped_roles(fixture_project: Path) -> None:
    assert role_table() == shipped_roles().roles


_SHIPPED = parse_roles("roots: {project: project_root, rel: release_root}\nroles:\n" + _ROW, "shipped")


@pytest.mark.parametrize(
    "text, message",
    [
        ("roles:\n  a: {root: project, path: docs/other.md, required: true}\n", "redefines the shipped roles a"),
        ("roles:\n  b: {root: rel, path: x.yaml, required: true}\n", "root 'rel' is not a key of roots"),
        ("roles:\n  b: {root: project, path: docs/a.md, required: true}\n", "name one target"),
        ("roots: {project: project_root}\nroles: {}\n", "holds only roles, not roots"),
        ("other: {}\n", "missing key roles"),
    ],
)
def test_project_table_refusals(text: str, message: str) -> None:
    with pytest.raises(PathRoleError, match=message):
        parse_project_roles(text, "own", _SHIPPED)


def test_unreadable_project_table_fails_loudly(tmp_path: Path) -> None:
    (tmp_path / PROJECT_ROLES).mkdir(parents=True)
    with pytest.raises(PathRoleError, match="cannot read the project role table"):
        load_roles(None, tmp_path)


def test_table_from_reads_the_split_tables_the_former_one_or_none() -> None:
    own = "roles:\n  b: {root: project, path: docs/b.md, required: true}\n"
    texts = {ROLES_REL: _VALID, "ontheloop/paths/roles.yaml": own}
    merged = table_from(texts.get, "ontheloop", "r")
    assert merged is not None and set(merged.roles) == {"a", "b"}
    shipped_only = table_from({ROLES_REL: _VALID}.get, "ontheloop", "r")
    assert shipped_only is not None and set(shipped_only.roles) == {"a"}
    former = table_from({FORMER_TABLE: _VALID}.get, "ontheloop", "r")
    assert former is not None and set(former.roles) == {"a"}
    assert table_from({}.get, "ontheloop", "r") is None
# timing trial, never merged
