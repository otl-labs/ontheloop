"""A contract that ships names no contract file that does not (rec-7287)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts import release_table
from scripts.paths import CONTRACTS_REL, ProjectPaths, current, resolve
from scripts.release import shipped_contract as sc
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths
from tests.fixtures.project_root import make_fixture_project

Project = tuple[ProjectPaths, release_table.Table]
ROWS = {
    "ours.yaml": "repository_only",
    "maybe.yaml": "{candidate: release_schema_defaults, rec: rec-1}",
    "personas/ours.txt": "repository_only",
    "ships.yaml": "release_schema_defaults",
    "split.yaml": "{split: [release_schema_defaults, repository_only], rec: rec-1}",
}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    root = make_fixture_project(tmp_path)
    declare_source_roots(root)
    declare_testpaths(root, "tests")
    contracts = root / CONTRACTS_REL
    (contracts / "personas").mkdir(parents=True)
    identity = (current().project_root / CONTRACTS_REL / "public-identity.yaml").read_text(encoding="utf-8")
    for name, text in {**dict.fromkeys(ROWS, "a: 1\n"), "public-identity.yaml": identity}.items():
        (contracts / name).write_text(text, encoding="utf-8")
    rows = "".join(f"  {CONTRACTS_REL}/{name}: {row}\n" for name, row in ROWS.items())
    return resolve(root), release_table.loads(f"files:\n{rows}")


def _found(value: object, project: Project, name: str = "") -> list[str]:
    paths, table = project
    return sc.own_names(yaml.safe_dump({"a": value}), table, paths, name=name)


def test_no_contract_that_ships_whole_names_one_that_does_not() -> None:
    table = release_table.load()
    listed = release_table.tracked_paths()
    assert any(sc._ships(table.resolve(path)) for path in listed if path.startswith(f"{CONTRACTS_REL}/"))
    assert sc.unshippable(table, listed) == []


def test_the_pending_list_only_gets_shorter() -> None:
    listed = release_table.load(current().project_root / "docs/contracts/release-classification.yaml").data[sc.PENDING]
    assert {(row["contract"], row["at"], row["target"]) for row in listed} <= {
        ("decision-entry.yaml", "significance.routing.cd_state_flip", "candidate-decision-ratification.yaml"),
        ("decision-kind.yaml", "semantics", "approval-routing.yaml"),
        ("decision-kind.yaml", "semantics", "north-star.yaml"),
    }


@pytest.mark.parametrize(
    ("value", "target"),
    [
        ("see docs/contracts/ours.yaml", "ours.yaml"),
        ("(ours.yaml some.key)", "ours.yaml"),
        ("ours.yaml#/a/b", "ours.yaml"),
        ("ends on ours.yaml.", "ours.yaml"),
        ("`docs/contracts/ours.yaml`'s rows", "ours.yaml"),
        ("./docs/contracts/ours.yaml", "ours.yaml"),
        ("$ROOT/docs/contracts/ours.yaml", "ours.yaml"),
        ("$ROOT/ours.yaml", "ours.yaml"),
        ("personas/ours.txt", "personas/ours.txt"),
        ("maybe.yaml", "maybe.yaml"),
        ("docs/contracts/deleted.yaml", "deleted.yaml"),
        ({"docs/contracts/ours.yaml": 1}, "ours.yaml"),
    ],
)
def test_a_contract_file_that_does_not_ship_is_found(value: object, target: str, project: Project) -> None:
    (found,) = _found(value, project)
    assert found.endswith(f" names a contract that does not ship ({target})")


@pytest.mark.parametrize(
    "value",
    [
        "docs/contracts/ships.yaml and split.yaml#x",
        "the ours contract",
        "config/ours.yaml, deleted.yaml, /etc/ours.yaml",
        "yours.yaml, ours.yaml-old and my-ours.yaml",
        "ours.yaml.bak and docs/contracts/ours.yaml.j2",
    ],
)
def test_what_ships_or_is_no_contract_is_not_found(value: str, project: Project) -> None:
    assert _found(value, project) == []


def test_a_pending_pointer_passes_only_at_its_place_and_only_while_it_is_there(project: Project) -> None:
    paths, table = project
    listed = [{"contract": "c.yaml", "at": "a.x", "target": "ours.yaml"}]
    project = paths, dataclasses.replace(table, data={**table.data, sc.PENDING: listed})
    assert _found({"x": "ours.yaml"}, project, "c.yaml") == []
    assert _found({"x": "ours.yaml"}, project, "d.yaml") == ["a.x names a contract that does not ship (ours.yaml)"]
    both = _found({"y": "ours.yaml"}, project, "c.yaml")
    assert both == [
        "a.y names a contract that does not ship (ours.yaml)",
        "a.x is in pending_pointers and names no such contract any more (ours.yaml)",
    ]


@pytest.mark.parametrize(
    "listed",
    [
        None,
        {},
        "c.yaml",
        ["c.yaml"],
        [{"contract": "c.yaml", "at": "a.x"}],
        [{"contract": "c.yaml", "at": "a.x", "target": 1}],
    ],
)
def test_a_pending_list_that_cannot_be_read_excuses_nothing(listed: object, project: Project) -> None:
    paths, table = project
    broken = dataclasses.replace(table, data={**table.data, sc.PENDING: listed})
    with pytest.raises(sc.NotShippable, match="pending_pointers must be a list of"):
        _found({"x": "ours.yaml"}, (paths, broken), "c.yaml")


def test_a_table_without_the_list_excuses_nothing(project: Project) -> None:
    assert _found({"x": "ours.yaml"}, project, "c.yaml") == ["a.x names a contract that does not ship (ours.yaml)"]
