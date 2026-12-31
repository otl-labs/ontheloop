"""Prose citations of On The Loop's decisions become otl ids, and what cannot is named (rec-6783)."""

from __future__ import annotations

import re

import pytest

from scripts.decisions import citations as citations_module
from scripts.decisions.citations import by_otl_id, citations, unread_citations
from scripts.decisions.ids import DecisionId


@pytest.mark.parametrize(
    ("text", "cited"),
    [
        ("per Decision 84.", "per otl-084."),
        ("Decision\n84", "otl-084"),
        ("Decision-53 and dec-184, dec:7", "otl-053 and otl-184, otl-007"),
        ("Decision 199 cl.5)", "otl-199#c5)"),
        ("Decision 173 clause 2(a) -- no", "otl-173 clause 2(a) -- no"),
        ("Decision 167 clause 3's cap", "otl-167#c3's cap"),
        ("Decision 224 cl.1 and cl.3 as updated", "otl-224#c1 and cl.3 as updated"),
        ("Decision 212 clauses 3 and 8), or", "otl-212 clauses 3 and 8), or"),
        ("Decision 310 cl.3-5; Decision 212 clause 2b", "otl-310 cl.3-5; otl-212 clause 2b"),
        ("Decision 92 pt 5, Decision 84 I-2", "otl-092 pt 5, otl-084 I-2"),
        ("Decisions 144, 202 and 225), and 3 more", "otl-144, otl-202 and otl-225), and 3 more"),
        ("Decisions 95, 96 clauses 1 and 3, and 97 clauses 1-4", "otl-095, otl-096 clauses 1 and 3, and otl-097 clauses 1-4"),
        ("Decisions 95/96/97, Decision 44/73", "otl-095/otl-096/otl-097, otl-044/otl-073"),
        ("Decisions 164-166", "otl-164 to otl-166"),
        ("Decision 271, 311 cl.2; T4.32 c4", "otl-271, otl-311#c2; T4.32 c4"),
        ("Decision 122/CD.28, Decision 244, 2026-11-03", "otl-122/CD.28, otl-244, 2026-11-03"),
        ("Decision-70-current-state", "otl-070-current-state"),
        ("otl-202#c4 and otl-292 cl.5", "otl-202#c4 and otl-292 cl.5"),
    ],
)
def test_a_citation_becomes_its_otl_id(text: str, cited: str) -> None:
    assert by_otl_id(text) == cited
    assert by_otl_id(cited) == cited
    assert unread_citations(cited) == []


@pytest.mark.parametrize(
    "text",
    [
        "Decision NNN or dec-NNN",
        "operator decision 2026-09-29",
        "decision-entry.yaml",
        "Decisions merge",
        "rec-84, 12 cl of wine",
        "rec-84 cl.2, T4.32 cl.3",
        "Dec 84",
        "decision-172-owner-half, decision_172_review",
    ],
)
def test_what_is_no_citation_is_left(text: str) -> None:
    assert by_otl_id(text) == text
    assert unread_citations(text) == []


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("Decision 122 and 116", "otl-122 and 116"),
        ("Decision 199, 30 days", "otl-199, 30"),
        ("Decision #84", "Decision #84"),
        ("Decision 2nd", "Decision 2nd"),
        ("Decision 0", "Decision 0"),
        ("Decision 2026-09-29", "Decision 2026-09-29"),
    ],
)
def test_what_has_no_otl_form_is_named(text: str, left: str) -> None:
    assert unread_citations(by_otl_id(text)) == [left]


@pytest.mark.parametrize(
    "text",
    [
        *("Decision 84-86", "Decision 84 - 86", "Decision 84\u201386", "Decision 84 \u2212 86", "Decision 84..86"),
        *("Decision 84 to 86", "Decisions 84 to 86", "Decision 84 through 86", "Decision 84 or 86", "Decision 84, or 86"),
        *(
            "Decision 84 and/or 86",
            "Decision 84; 86",
            "Decision 84 and #86",
            "Decision 84 (and 86)",
            "Decision 84 as well as 86",
            "Decision 84 up to 86",
            "Decision 84 vs 86",
            "Decision 84 vs. 86",
            "DECISION-84",
            "decision-84 cl.2",
            "decision_84, 85",
        ),
        *("Decision 84 cl.3 to 5", "Decision 84 cl.3 or 5", "Decision 84 clause 2(a) or 86", "Decision 84 clauses 1-3; 86"),
        *(
            "decision 84",
            "decisions 84 and 85",
            "DECISION 84",
            "Decision84",
            "Decision_84",
            "Decision\u201184",
            "DEC-084",
            "Dec:84",
            "dec_084",
        ),
        *("Decisions: 84", "Decision No. 84", "Decision Nos. 84", "Decision number 84", "Decision (84)", "Decision [84]"),
        *("otl-84", "OTL-084", "otl:84", "otl 084", "otl84"),
        *("rule (95 cl.1/cl.2)", "95 clause 2", "95 Clause 2", "95cl.2", "95 pt 5", "95 section 3", "ISO 9001 cl.5"),
    ],
)
def test_unread_joiners_and_case_variants_are_named(text: str) -> None:
    assert len(unread_citations(by_otl_id(text))) == 1


_WORDS = ("to", "through", "thru", "until", "and/or", "and", "or", "nor", "plus", "as well as", "up to", "versus", "vs", "vs.")
_SIGNS = ("&", "+", ";", ",", "-", "\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015", "\u2212", "..", "...")
_SIGN_AND_WORD = (", and", ", or", "; to")
_JOINERS = (*(f" {joiner} " for joiner in (*_WORDS, *_SIGNS, *_SIGN_AND_WORD)), " / #", " (and ")


def test_joiner_cases_cover_the_module_vocabulary() -> None:
    after_sign = [case.split()[1] for case in _SIGN_AND_WORD]
    for patterns, cases in ((citations_module._WORDS, _WORDS), (citations_module._AFTER_SIGN, after_sign)):
        assert [p for p in patterns if not any(re.fullmatch(p, case) for case in cases)] == []
    assert [p for p in citations_module._SIGN.split("|") if not any(re.fullmatch(p, sign) for sign in _SIGNS)] == []
    assert {sign for sign in map(chr, range(0x10000)) if re.fullmatch(citations_module._SIGN, sign)} <= set("".join(_JOINERS))


@pytest.mark.parametrize("joiner", _JOINERS)
def test_every_joiner_is_refused_and_named_in_full(joiner: str) -> None:
    assert unread_citations(by_otl_id(f"see Decision 84{joiner}86 there")) == [f"otl-084{joiner}86"]


# Each join of a list the module reads, and what stands between the two ids after it.
_LIST_JOINS = {", and ": ", and ", ", ": ", ", " and ": " and ", "/": "/", " & ": " & ", " + ": " + ", "-": " to "}


@pytest.mark.parametrize(("join", "written"), _LIST_JOINS.items())
def test_a_list_join_gives_each_number_its_id(join: str, written: str) -> None:
    assert by_otl_id(f"see Decisions 84{join}86 there") == f"see otl-084{written}otl-086 there"


def test_every_list_joiner_has_a_case() -> None:
    patterns = citations_module._LIST
    assert [p for p in patterns if not any(re.fullmatch(p, join) for join in _LIST_JOINS)] == []
    read = re.compile("|".join(patterns), re.IGNORECASE)
    signs = {sign for sign in map(chr, range(0x10000)) if read.fullmatch(sign)}
    assert signs <= {join.strip() for join in _LIST_JOINS}
    words = {word for p in patterns for word in re.findall(r"[a-z]{2,}", re.sub(r"\\.", " ", p))}
    assert words <= set(re.findall(r"[a-z]+", " ".join(_LIST_JOINS)))


def test_a_clause_of_an_unnamed_document_is_never_read_as_a_decision() -> None:
    text = "Decision 97's rule (95 cl.1/cl.2, 96 cl.4) and ISO 9001 cl.5"
    assert by_otl_id(text) == text.replace("Decision 97", "otl-097")
    assert unread_citations(by_otl_id(text)) == ["95 cl.1", "96 cl.4", "9001 cl.5"]


def test_the_otl_id_comes_from_the_id_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DecisionId, "__str__", lambda self: f"{self.issuer}_{self.number}")
    grammar = re.compile(r"(?P<issuer>otl)_(?P<number>\d+)(?P<clause>)")
    assert by_otl_id("per Decision 84", grammar=grammar) == "per otl_84"


def test_citations_give_place_and_otl_form() -> None:
    text = "per Decision 84 cl.2,\nand Decisions 85 and 86"
    assert [(text[c.start : c.end], c.otl) for c in citations(text)] == [
        ("Decision 84 cl.2", "otl-084#c2"),
        ("Decisions 85 and 86", "otl-085 and otl-086"),
    ]
    assert list(citations("otl-084, decision 84")) == []
