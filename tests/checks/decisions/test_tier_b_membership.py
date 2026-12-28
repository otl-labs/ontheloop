"""Mirror test for scripts/checks/decisions/tier_b_membership.py."""

from __future__ import annotations

import pytest
import yaml

from scripts.checks import _common
from scripts.checks._enforces import Edges
from scripts.checks.decisions import tier_b_membership as membership
from scripts.checks.decisions.tier_b_membership import Decision, Mechanism
from scripts.decisions.ids import load_id_grammar

_KNOWN = {
    10: Decision(None, frozenset({1, 2})),
    20: Decision(None, frozenset()),
    30: Decision(20, frozenset({1})),
    40: Decision(None, frozenset({1})),
}


def _m(name: str, *ids: str, bucket: str | None = "core_engine", why: str = "Because.") -> Mechanism:
    return Mechanism("check", name, bucket, Edges(ids, why))


def _build(mechanisms, include=()):
    return membership.build(mechanisms, list(include), _KNOWN, load_id_grammar())


def test_membership_generated_from_enforces_edges() -> None:
    document, problems = _build(
        [_m("b", "otl-020", "otl-010#c2"), _m("a", "otl-010#c1", "otl-010"), Mechanism("check", "z", "core_engine", None)],
        [{"id": "otl-040", "reason": "Adopters copy it."}],
    )
    assert problems == []
    assert document == {
        "schema_version": 1,
        "decisions": [
            {"id": "otl-010", "via": ["check:a", "check:b"], "optional": False},
            {"id": "otl-020", "via": ["check:b"], "optional": False},
            {"id": "otl-040", "via": ["include"], "optional": False},
        ],
        "undeclared": ["check:z"],
    }


def test_optional_only_when_every_source_is_an_optional_profile() -> None:
    document, _ = _build([_m("a", "otl-010", "otl-020", bucket="optional_profile"), _m("b", "otl-020")])
    assert [row["optional"] for row in document["decisions"]] == [True, False]


def test_a_check_that_does_not_ship_is_neither_listed_nor_undeclared() -> None:
    document, problems = _build([Mechanism("check", "a", None, None)])
    assert (document["decisions"], document["undeclared"], problems) == ([], [], [])


@pytest.mark.parametrize(
    ("mechanism", "expected"),
    [
        (_m("a", "Decision 10"), membership.WRITE_THE_ID),
        (_m("a", "dec-010"), membership.WRITE_THE_ID),
        (_m("a", "otl-099"), membership.NAME_A_LIVE_ONE),
        (_m("a", "otl-030"), f"superseded by Decision 20; {membership.NAME_THE_SUCCESSOR}"),
        (_m("a", "otl-010#c3"), membership.NAME_A_REAL_CLAUSE),
        (_m("a", why=" "), membership.WRITE_A_WHY),
        (_m("a", why="one\ntwo"), membership.WRITE_A_WHY),
        (_m("a", why="one\rtwo"), membership.WRITE_A_WHY),
        (_m("a", why="one\u2028two"), membership.WRITE_A_WHY),
        (_m("a", why=None), membership.WRITE_A_WHY),  # type: ignore[arg-type]
        (_m("a", "otl-010", bucket=None), membership.DROP_THE_DECLARATION),
    ],
)
def test_a_bad_declaration_is_a_problem_naming_the_check(mechanism: Mechanism, expected: str) -> None:
    document, problems = _build([mechanism])
    assert len(problems) == 1 and problems[0].startswith("check:a") and expected in problems[0]
    assert document["decisions"] == []


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([{"id": "otl-010", "reason": ""}], membership.FIX_THE_ROW),
        ([{"id": "otl-010"}], membership.FIX_THE_ROW),
        ([{"id": "otl-010", "reason": 5}], membership.FIX_THE_ROW),
        (["otl-010"], membership.FIX_THE_ROW),
        ([{"id": "otl-010#c1", "reason": "r"}], membership.ONE_WHOLE_ROW),
        ([{"id": "otl-010", "reason": "r"}, {"id": "otl-010", "reason": "r"}], membership.ONE_WHOLE_ROW),
        ([{"id": "otl-030", "reason": "r"}], membership.NAME_THE_SUCCESSOR),
        ([{"id": "otl-020", "reason": "r"}], membership.DROP_THE_ROW),
    ],
)
def test_a_bad_include_row_is_a_problem(rows, expected: str) -> None:
    _, problems = _build([_m("a", "otl-020")], rows)
    assert len(problems) == 1 and expected in problems[0]


@pytest.mark.parametrize("include", [None, {}, "otl-010"])
def test_an_include_list_that_is_not_a_list_is_a_problem(include: object) -> None:
    _, problems = membership.build([], include, _KNOWN, load_id_grammar())
    assert len(problems) == 1 and membership.WRITE_THE_LIST in problems[0]


def test_a_wrapped_line_that_starts_with_a_number_is_not_a_clause(tmp_path) -> None:
    (tmp_path / "docs").mkdir()
    index = '{"decisions": [{"number": 7, "live": true, "superseded_by": null}]}'
    (tmp_path / membership.INDEX_REL).write_text(index, encoding="utf-8")
    body = "## Decision 7: T\n\n1. One\n2. Two, at most\n   1500. bytes\n"
    (tmp_path / membership.CORPUS_REL).write_text(body, encoding="utf-8")
    assert membership.decisions(tmp_path)[7].clauses == {1, 2}


def test_the_committed_list_is_what_the_checks_and_include_list_generate() -> None:
    document, problems = membership.current()
    assert problems == []
    assert (_common.ROOT / membership.LIST_REL).read_text(encoding="utf-8") == membership.render(document)
    assert yaml.safe_load(membership.render(document)) == document


def test_every_shipping_decisions_check_declares_its_edges() -> None:
    from scripts.checks.contracts import release_table
    from scripts.checks.decisions import _manifest

    ours = {entry.name for entry in _manifest.ENTRIES}
    found = [m for m in membership.check_mechanisms(release_table.load()) if m.name in ours and m.bucket]
    assert len(found) >= 7
    assert [m.name for m in found if m.edges is None] == []


def test_cli_check_fails_on_a_stale_list_and_write_repairs_it(tmp_path, monkeypatch, capsys) -> None:
    document = {"schema_version": 1, "decisions": [], "undeclared": []}
    monkeypatch.setattr(membership, "current", lambda: (document, []))
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    (tmp_path / "config/release").mkdir(parents=True)
    assert membership.main(["--check"]) == 1
    assert membership.main(["--write"]) == 0
    assert membership.main(["--check"]) == 0
    monkeypatch.setattr(membership, "current", lambda: (document, ["broken"]))
    assert membership.main(["--write"]) == 1
    assert "PROBLEM: broken" in capsys.readouterr().out
