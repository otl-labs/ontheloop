"""Declared sub-tree: a closed set whose listed members are admitted and every other nested file still fails."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts import _population
from tests.fixtures.declared_subtrees import ROW, tree, with_own_part


def test_listed_members_are_admitted(tmp_path: Path) -> None:
    assert _population.subtree_member_failures(tree(tmp_path), [ROW]) == []


def test_unlisted_file_fails(tmp_path: Path) -> None:
    cdir = tree(tmp_path)
    (cdir / "sub" / "b.txt").write_text("x\n", encoding="utf-8")
    assert any("b.txt is not listed" in f for f in _population.subtree_member_failures(cdir, [ROW]))


def test_wrong_extension_fails(tmp_path: Path) -> None:
    cdir = tree(tmp_path)
    (cdir / "sub" / "a.md").write_text("x\n", encoding="utf-8")
    index = yaml.safe_load((cdir / "idx.yaml").read_text())
    index["members"].append({"contract": "docs/contracts/sub/a.md", "rendered": "docs/contracts/sub/rendered/a.txt"})
    (cdir / "idx.yaml").write_text(yaml.safe_dump(index), encoding="utf-8")
    assert any("extension outside" in f for f in _population.subtree_member_failures(cdir, [ROW]))


def test_listed_but_missing_member_fails(tmp_path: Path) -> None:
    cdir = tree(tmp_path)
    (cdir / "sub" / "a.yaml").unlink()
    assert any("listed member sub/a.yaml has no file" in f for f in _population.subtree_member_failures(cdir, [ROW]))


def test_member_carrying_contract_block_fails(tmp_path: Path) -> None:
    cdir = tree(tmp_path)
    (cdir / "sub" / "a.yaml").write_text("contract: {id: x, class: D}\n", encoding="utf-8")
    assert any("carries a top-level contract block" in f for f in _population.subtree_member_failures(cdir, [ROW]))


@pytest.mark.parametrize(
    "overrides",
    [
        {"contract": {"id": "idx", "class": "A", "evaluator": {"check": "some_check"}}},
        {"contract": {"id": "idx", "class": "D", "evaluator": {"check": "other_check"}}},
    ],
)
def test_index_must_be_class_d_with_the_rows_evaluator(tmp_path: Path, overrides: dict[str, Any]) -> None:
    assert _population.subtree_member_failures(tree(tmp_path, overrides), [ROW])


def test_nested_file_under_undeclared_directory_is_not_admitted() -> None:
    assert not _population.under_declared_subtree("other/x.yaml", [ROW])
    assert _population.under_declared_subtree("sub/x.yaml", [ROW])
    assert not _population.is_governed_extension_depth("sub/a.yaml")


def test_missing_key_means_no_subtrees(tmp_path: Path) -> None:
    path = tmp_path / "pop.yaml"
    path.write_text("contract: {id: x}\n", encoding="utf-8")
    assert _population.load_declared_subtrees(path) == []


def test_real_population_declares_the_personas_subtree() -> None:
    rows = _population.load_declared_subtrees(Path("docs/contracts/contract-population.yaml"))
    assert [r["path"] for r in rows] == ["personas/"]


def test_real_tree_passes(real_tree_run) -> None:
    assert real_tree_run.failed == ()


def test_a_member_the_projects_own_part_lists_is_admitted(tmp_path: Path) -> None:
    cdir, row = with_own_part(tmp_path, "members: [{contract: docs/contracts/sub/own.yaml}]\n")
    assert _population.subtree_member_failures(cdir, [row]) == []
    assert any("own.yaml is not listed" in f for f in _population.subtree_member_failures(cdir, [ROW]))
    (cdir / "sub" / "own.yaml").unlink()
    assert any("listed member sub/own.yaml has no file" in f for f in _population.subtree_member_failures(cdir, [row]))


def test_the_personas_subtree_reads_both_parts() -> None:
    (row,) = _population.load_declared_subtrees(Path("docs/contracts/contract-population.yaml"))
    assert row["instance_role"] == "persona_index_instance"
