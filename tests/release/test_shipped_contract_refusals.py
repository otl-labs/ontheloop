"""What cannot ship is refused with a reason that names the file, and never with another error (rec-7027)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts.decisions.ids import IdGrammarError
from scripts.release import shipped_contract as sc
from tests.fixtures.contract_project import contract_project
from tests.fixtures.declared_testpaths import declare_source_roots, declare_testpaths

SHIPS = "release_schema_defaults"
HEAD = "contract: {id: x}\n"


def test_mapping_history_and_bad_dates_are_refused() -> None:
    refused = {
        "terms: {b: {amendment_log: {date: x}}}": "a.yaml: change history at terms.b.amendment_log, which",
        "terms: [{previous_versions: {v1: x}}]": "a.yaml: change history at terms.0.previous_versions, which",
        "a: [1,": "a.yaml: while parsing a flow",
        "since: 2026-13-45": "a.yaml: month must be in 1..12",
        "flag: !!bool maybe": "a.yaml: cannot be read as YAML (KeyError('maybe'))",
        "count: !!int ''": "a.yaml: cannot be read as YAML (IndexError(",
        "at: !!timestamp nope": "a.yaml: cannot be read as YAML (AttributeError(",
        "a: &x {b: *x}": "a.yaml: repeats a value by a YAML alias",
        "a: &x [*x]": "a.yaml: repeats a value by a YAML alias",
        "a: [&x [1], *x]": "a.yaml: repeats a value by a YAML alias",
        "a: &x {b: 1}\nc: *x": "a.yaml: repeats a value by a YAML alias",
        "a: &x word\nb: *x": "a.yaml: repeats a value by a YAML alias",
        "a: &x {b: 1}\nc: {<<: *x}": "a.yaml: repeats a value by a YAML alias",
        f"a: {'[' * 60}{']' * 60}": "a.yaml: holds a set, a pair list or a value nested",
        "terms: {amendment_log: !!set {a}}": "a.yaml: holds a set, a pair list or a value nested",
        "terms: !!omap [amendment_log: [1]]": "a.yaml: holds a set, a pair list or a value nested",
    }
    for text, reason in refused.items():
        with pytest.raises(sc.NotShippable, match=f"^{re.escape(reason)}"):
            sc.shipped_form("a.yaml", f"{HEAD}{text}\n")
    for text in ("terms: {amendment_log: a word}", "terms: {amendment_log: {}}", "since: 2026-12-13", "a: &x [1]", "a: '*x'"):
        assert sc.shipped_form("a.yaml", f"{HEAD}{text}\n")


def test_a_chain_of_aliases_does_not_hang() -> None:
    chain = "".join(f"l{n}: &l{n} [{', '.join([f'*l{n - 1}'] * 9)}]\n" for n in range(1, 31))
    with pytest.raises(sc.NotShippable, match="^a.yaml: repeats a value by a YAML alias"):
        sc.shipped_form("a.yaml", f"{HEAD}l0: &l0 [a]\n{chain}")


@pytest.mark.parametrize(
    "families", ["[]", "[{family: ''}]", "[{family: 'kept-name, '}]", "[{family: '*'}]", "[{family: .}]", "[{family: _}]"]
)
def test_an_empty_family_list_is_a_reason(tmp_path: Path, families: str) -> None:
    identity = f"frozen_identifiers: {{families: {families}}}\n"
    project, _ = contract_project(tmp_path, {"a.yaml": SHIPS}, {"a.yaml": HEAD, "public-identity.yaml": identity})
    with pytest.raises(sc.NotShippable, match="^public-identity.yaml: frozen_identifiers.families holds no name"):
        sc.shipped_contract("a.yaml", project)


def test_an_unreadable_identity_list_is_not_shippable(tmp_path: Path) -> None:
    project, _ = contract_project(tmp_path, {"a.yaml": SHIPS}, {"a.yaml": HEAD})
    (project.project_root / "docs/contracts/public-identity.yaml").unlink()
    with pytest.raises(sc.NotShippable, match="^public-identity.yaml: "):
        sc.shipped_contract("a.yaml", project)


def test_an_unreadable_contract_is_not_shippable(tmp_path: Path) -> None:
    project, _ = contract_project(tmp_path, {"a.yaml": SHIPS, "gone.yaml": SHIPS}, {"a.yaml": HEAD})
    declare_source_roots(project.project_root)
    declare_testpaths(project.project_root, "tests")
    assert sc.shipped_contract("a.yaml", project)
    (project.project_root / "docs/contracts/a.yaml").write_bytes(b"note: \xff\n")
    for name in ("a.yaml", "gone.yaml"):
        with pytest.raises(sc.NotShippable, match=f"^{name}: "):
            sc.shipped_contract(name, project)


@pytest.mark.parametrize("error", [IdGrammarError("KeyError"), ValueError("KeyError")])
def test_an_unusable_id_grammar_names_its_own_contract(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def broken() -> None:
        raise error

    monkeypatch.setattr(sc, "load_id_grammar", broken)
    with pytest.raises(sc.NotShippable, match=r"^decision-entry\.yaml: id_grammar cannot be used \(KeyError\)$"):
        sc.shipped_form("a.yaml", HEAD)
