"""Mirror of packages/ontheloop-py/src/ontheloop/paths/at_ref.py."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from ontheloop.paths.at_ref import FORMER, FORMER_TABLE, candidates_at, rel_in_table, rel_or, table_from, tree_reader, tree_rel
from ontheloop.paths.roles import ROLES_REL, PathRoleError, UnknownRole, parse_roles

_HDR = "roots: {project: project_root, instance: instance_root}\nroles:\n"
_OLD = _HDR + "  verification_registry: {root: project, path: config/agent/verification_registry/, required: true}\n"
_NEW = _HDR + "  verification_registry: {root: instance, path: verification_registry/, required: true}\n"
_RUNTIME = "roots: {runtime: runtime_root}\nroles:\n  verification_registry: {root: runtime, path: x/, required: false}\n"
_HEAD = "ontheloop/verification_registry/"
_FORMER = FORMER["verification_registry"]
_OWN = "ontheloop/paths/roles.yaml"


def _at(texts: dict[str, str]) -> Callable[[str], str | None]:
    return texts.get


def test_ref_row_wins() -> None:
    assert candidates_at("verification_registry", _at({ROLES_REL: _OLD}), "ontheloop", _HEAD, "r") == [_FORMER]
    assert candidates_at("verification_registry", _at({ROLES_REL: _NEW}), "ontheloop", _HEAD, "r") == [_HEAD]
    assert rel_in_table(parse_roles(_NEW, "r"), "verification_registry", "") == "verification_registry/"


def test_no_table_gives_former_then_head() -> None:
    assert candidates_at("verification_registry", _at({}), "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]


def test_missing_row_gives_former_then_head() -> None:
    table = "roots: {project: project_root}\nroles:\n  other: {root: project, path: a.yaml, required: true}\n"
    assert candidates_at("verification_registry", _at({ROLES_REL: table}), "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]


def test_other_root_gives_former_then_head() -> None:
    assert candidates_at("verification_registry", _at({ROLES_REL: _RUNTIME}), "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]


def test_role_without_former_gives_head_only() -> None:
    assert candidates_at("plans", _at({}), "ontheloop", "docs/plans/", "r") == ["docs/plans/"]


def test_unparseable_table_falls_back() -> None:
    assert candidates_at("verification_registry", _at({ROLES_REL: "roots: ["}), "ontheloop", _HEAD, "r") == [_FORMER, _HEAD]


def test_a_ref_before_the_move_reads_its_table_at_the_old_place() -> None:
    assert FORMER_TABLE == "scripts/paths/roles.yaml"
    read = _at({FORMER_TABLE: _OLD})
    assert candidates_at("verification_registry", read, "ontheloop", _HEAD, "r") == [_FORMER]
    own = "roles:\n  widgets: {root: instance, path: widgets/, required: true}\n"
    assert candidates_at("widgets", _at({FORMER_TABLE: _OLD, _OWN: own}), "ontheloop", "head/", "r") == ["ontheloop/widgets/"]


def test_a_ref_after_the_move_reads_both_tables_and_never_the_old_place() -> None:
    own = "roles:\n  widgets: {root: instance, path: widgets/, required: true}\n"
    read = _at({ROLES_REL: _NEW, _OWN: own, FORMER_TABLE: "tables: {shipped: x}\n"})
    table = table_from(read, "ontheloop", "r")
    assert table is not None and set(table.roles) == {"verification_registry", "widgets"}
    assert candidates_at("widgets", read, "ontheloop", "head/", "r") == ["ontheloop/widgets/"]


def test_a_tree_with_no_table_has_none() -> None:
    assert table_from(_at({}), "ontheloop", "r") is None


def test_a_broken_project_table_names_its_file() -> None:
    with pytest.raises(PathRoleError, match=f"r:{_OWN}"):
        table_from(_at({ROLES_REL: _NEW, _OWN: "x: 1\n"}), "ontheloop", "r")


def test_a_working_tree_reads_like_a_ref(tmp_path: Path) -> None:
    read = tree_reader(tmp_path)
    assert table_from(read, "ontheloop", "tree") is None
    (tmp_path / ROLES_REL).parent.mkdir(parents=True)
    (tmp_path / ROLES_REL).write_text(_NEW, encoding="utf-8")
    table = table_from(read, "ontheloop", "tree")
    assert table is not None and set(table.roles) == {"verification_registry"}


_TROOTS = "roots: {project: project_root, instance: instance_root, runtime: runtime_root}\nroles:\n"
_TSHIPPED = _TROOTS + (
    "  log: {root: project, path: docs/LOG.md, required: true}\n"
    "  plans: {root: project, path: docs/plans/, required: true}\n"
    "  cache: {root: runtime, path: cache/, required: false}\n"
)
_TOWN = "roles:\n  mine: {root: instance, path: mine.yaml, required: true}\n"


def test_rel_or_gives_the_default_for_a_role_without_a_path() -> None:
    rel_of = tree_rel({ROLES_REL: _TSHIPPED}.get, "inst", "base")
    assert rel_or(rel_of, "log", "none") == "docs/LOG.md"
    assert rel_or(rel_of, "cache", "none") == "none"


def test_tree_rel_reads_both_tables_of_one_tree() -> None:
    rel_of = tree_rel({ROLES_REL: _TSHIPPED, "inst/paths/roles.yaml": _TOWN}.get, "inst", "base")
    assert (rel_of("log"), rel_of("plans"), rel_of("mine")) == ("docs/LOG.md", "docs/plans/", "inst/mine.yaml")
    with pytest.raises(UnknownRole, match="base: unknown role 'gone'"):
        rel_of("gone")
    with pytest.raises(PathRoleError, match="'cache' has no path in the project"):
        rel_of("cache")


def test_tree_rel_reads_a_tree_from_before_the_tables_split() -> None:
    assert tree_rel({FORMER_TABLE: _TSHIPPED}.get, "inst", "base")("log") == "docs/LOG.md"


@pytest.mark.parametrize("tables", [{}, {ROLES_REL: "roots: ["}])
def test_a_tree_without_a_readable_table_fails_only_when_a_role_is_asked_for(tables: dict[str, str]) -> None:
    rel_of = tree_rel(tables.get, "inst", "base")
    with pytest.raises(PathRoleError, match="base"):
        rel_of("log")
