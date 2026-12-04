"""Mirror tests for scripts/paths/roles.py (rec-5908)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from scripts.paths import PathRoleError, UnknownRole, resolve, role, role_table
from scripts.paths.roles import DIRECTORY_ROOTS, ROLES_REL, load_roles, parse_roles, reset_cache
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import make_fixture_project

_VALID = "roots: {project: project_root}\nroles:\n  a: {root: project, path: docs/a.md, required: true}\n"


def test_role_resolves_under_fixture_project_root(fixture_project: Path) -> None:
    assert role("plans") == fixture_project / "docs/plans/"
    assert role("decisions") == fixture_project / "docs/DECISIONS.md"


def test_unknown_role_fails_loudly(fixture_project: Path) -> None:
    with pytest.raises(UnknownRole) as err:
        role("no_such_role")
    text = str(err.value)
    assert ROLES_REL in text
    assert "decisions, decisions_archive, decisions_index, plans, post_merge_proof_contract, roadmap, roadmap_archive" in text


def test_each_root_joins_its_path(tmp_path: Path) -> None:
    release = tmp_path / "release"
    (release / "docs/contracts").mkdir(parents=True)
    real = Path(__file__).resolve().parents[1] / "docs/contracts/project-configuration.yaml"
    (release / "docs/contracts/project-configuration.yaml").write_text(real.read_text(encoding="utf-8"), encoding="utf-8")
    (release / ROLES_REL).write_text(
        "roots: {p: project_root, i: instance_root, r: runtime_root, rel: release_root}\nroles:\n"
        "  r_i: {root: i, path: x/i.md, required: false}\n  r_p: {root: p, path: x/p.md, required: false}\n"
        "  r_r: {root: r, path: x/r.md, required: false}\n  r_rel: {root: rel, path: x/rel.md, required: false}\n",
        encoding="utf-8",
    )
    project = make_fixture_project(tmp_path)
    paths = resolve(project, release_root=release)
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
    tree = ast.parse((Path(__file__).resolve().parents[1] / "scripts/paths/roles.py").read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module if node.module.startswith("scripts") else node.module.split(".")[0])
    first_party = {m for m in modules if m.split(".")[0] in {"scripts", "src", "tests"}}
    assert first_party == {"scripts.paths.roots"}
    assert all(m in sys.stdlib_module_names or m in {"yaml", "scripts.paths.roots"} for m in modules)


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
        load_roles(tmp_path)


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
    release = tmp_path / "release"
    (release / ROLES_REL).parent.mkdir(parents=True)
    (release / ROLES_REL).write_text(_VALID, encoding="utf-8")
    try:
        assert set(load_roles(release).roles) == {"a"}
        (release / ROLES_REL).write_text(_VALID + "  b: {root: project, path: docs/b.md, required: true}\n", encoding="utf-8")
        assert set(load_roles(release).roles) == {"a"}
        reset_cache()
        assert set(load_roles(release).roles) == {"a", "b"}
    finally:
        reset_cache()


@pytest.mark.parametrize("path", ["C:/x", "D:x.yaml"])
def test_drive_letter_path_refused(path: str) -> None:
    with pytest.raises(PathRoleError):
        parse_roles(_table(rows=f"  a: {{root: project, path: '{path}', required: true}}\n"), "label")


def test_roles_rel_unchanged() -> None:
    assert ROLES_REL == "docs/contracts/path-roles.yaml"
