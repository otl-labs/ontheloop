"""Prose citations of On The Loop's decisions become otl ids, and what cannot is named (rec-6783)."""

from __future__ import annotations

import pytest

from scripts.decisions.citations import by_otl_id, unread_citations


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
        ("rule (95 cl.1/cl.2, 96 cl.4)", "rule (otl-095#c1/cl.2, otl-096#c4)"),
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
    ],
)
def test_what_has_no_otl_form_is_named(text: str, left: str) -> None:
    assert unread_citations(by_otl_id(text)) == [left]
