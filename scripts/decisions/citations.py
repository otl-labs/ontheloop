"""On The Loop's decisions, cited in prose, as otl ids (rec-6783; otl-294#c4).

by_otl_id rewrites the forms this repository writes: "Decision 84", "Decisions 84, 85 and 86", "dec-084", "dec:84". It guesses
at no other: unread_citations names what is left that looks like a citation (another case, a range by word or dash, a bare
number after an id, a clause of an unnamed document), and its reader refuses the text, because a wrong id ships silently and
a refusal costs one rewording. An id is only ever read or written through scripts.decisions.ids; the patterns here find where a
citation stands, not what an id is. One plain clause becomes the id's own; a list or range of clauses, a sub-clause and a
point have no id form and stay as words after it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import NamedTuple

from scripts import decisions_md
from scripts.decisions.ids import DecisionId, load_id_grammar, parse_decision_id

_QUALIFIER = decisions_md._CLAUSE_QUALIFIER
_SEED = re.compile(r"\b(?:(?P<many>Decisions)[\s-]+|Decision[\s-]+|dec[-:])(?=\d)")
_NUMBER = re.compile(r"(0*[1-9]\d*)(?!\w|\.\d|-\d\d-\d\d)")
_ONE_CLAUSE = re.compile(r"\s+(?:clause|cl\.)\s*([1-9]\d*)(?![\w(]|\s*[-/]\s*\d)", re.IGNORECASE)
_CLAUSES = re.compile(r"\s+" + _QUALIFIER, re.IGNORECASE)
# What joins two numbers: patterns, each of which tests/decisions/test_citations.py has to hold a case for. A list's are read
# and written as they stand, a hyphen as "to"; the words and signs below are refused.
_LIST = (r"\s*,\s*and\s+", r"\s*,\s*", r"\s+and\s+", r"\s*[/&+]\s*", "-")
_NEXT = re.compile(rf"({'|'.join(_LIST)})(?=\d+(?P<own>\s+{_QUALIFIER})?)", re.IGNORECASE)
_NO_DATE = r"(?!\d{4}-\d\d-\d\d)"
_WORDS = ("to", "through", "thru", "until", "and/or", "and", "n?or", "plus", "as well as", "up to", "versus", r"vs\.?")
_SIGN = r"[/&+;,\u2010-\u2015\u2212-]|\.\.+"
_AFTER_SIGN = ("and", "or", "to")
_JOINED = rf"(?:{_SIGN})\s*(?:(?:{'|'.join(_AFTER_SIGN)})\s+)?|(?:{'|'.join(_WORDS)})\s+"
_LEFT = re.compile(
    "|".join(
        (
            # the word or the prefix, in any spelling; "Dec 84" and the slug decision-84-notes are no citation
            r"\bDecisions?[\s_\u2010-\u2015-]+#?\d[\w.-]*",
            rf"(?i:\bdecisions?\s*[:(\[#]?\s*(?:(?:nos?|numbers?)\b[.:]?\s*)?#?){_NO_DATE}\d[\w.-]*",
            r"\bDECISIONS?[-_]+\d[\w.-]*|\bdecisions?[-_]\d+(?![\w-])",
            r"(?i:\bdec[-:_])\d[\w.-]*",
            # an otl id in another spelling
            r"\botl-\d{1,2}\b|\bOTL-\d+|(?i:\botl[\s:_]?)\s*\d+",
            # a bare number joined to an id or to the clauses after it
            rf"\botl-\d+(?:#c\d+)?(?>(?i:\s+{_QUALIFIER})?)\s*\(?(?:{_JOINED})#?{_NO_DATE}\d+\b",
            # a clause of a document that is not named
            rf"(?<![\w.#/-])\d+(?i:\s*{_QUALIFIER})",
        )
    )
)


class Citation(NamedTuple):
    start: int
    end: int
    otl: str


def _run(text: str, at: int, many: bool, grammar: re.Pattern[str]) -> tuple[str, int] | None:
    """The ids from the number at `at` through the last one its list holds, and where that list ends."""
    out = ""
    while found := _NUMBER.match(text, at):
        clause = _ONE_CLAUSE.match(text, found.end())
        cited = DecisionId("otl", int(found[1]), int(clause[1]) if clause else None)
        out += str(parse_decision_id(str(cited), grammar=grammar))
        at = clause.end() if clause else found.end()
        words = None if clause else _CLAUSES.match(text, at)
        if words:
            out, at = out + words[0], words.end()
        after = _NEXT.match(text, at)
        if not after or not (many or after["own"] or after[1].strip() == "/") or not _NUMBER.match(text, after.end()):
            return out, at
        out += " to " if after[1] == "-" else after[1]
        at = after.end()
    return (out, at) if out else None


def citations(text: str, *, grammar: re.Pattern[str] | None = None) -> Iterator[Citation]:
    """Each citation by_otl_id rewrites, in order. A caller with many texts passes the grammar, else it is read here."""
    ids = grammar if grammar is not None else load_id_grammar()
    at = 0
    for seed in _SEED.finditer(text):
        run = _run(text, seed.end(), bool(seed["many"]), ids) if seed.start() >= at else None
        if run:
            at = run[1]
            yield Citation(seed.start(), at, run[0])


def by_otl_id(text: str, *, grammar: re.Pattern[str] | None = None) -> str:
    """The text with each citation as its otl id."""
    out, at = "", 0
    for found in citations(text, grammar=grammar):
        out, at = out + text[at : found.start] + found.otl, found.end
    return out + text[at:]


def unread_places(text: str) -> Iterator[tuple[int, str]]:
    """(start, text) of what still looks like a citation of a decision and has no otl form."""
    return ((found.start(), found[0]) for found in _LEFT.finditer(text))


def unread_citations(text: str) -> list[str]:
    """What still looks like a citation of a decision and has no otl form."""
    return [spelled for _, spelled in unread_places(text)]
