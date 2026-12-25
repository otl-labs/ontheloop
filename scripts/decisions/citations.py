"""On The Loop's decisions, cited in prose, as otl ids (rec-6783; otl-294#c4).

by_otl_id rewrites every citation of a decision; unread_citations names what is left that looks like one. An id is only ever
read or written through scripts.decisions.ids; the patterns here find where a citation stands, not what an id is. One plain
clause becomes the id's own; a list or range of clauses, a sub-clause and a point have no id form and stay as words after it.
"""

from __future__ import annotations

import re

from scripts import decisions_md
from scripts.decisions.ids import load_id_grammar, parse_decision_id

_QUALIFIER = decisions_md._CLAUSE_QUALIFIER
_SEED = re.compile(r"\b(?:(?P<many>Decisions)[\s-]+|Decision[\s-]+|dec[-:])(?=\d)|(?<![\w.#/-])(?=\d+\s+cl\.\s*\d)")
_NUMBER = re.compile(r"(0*[1-9]\d*)(?!\w|\.\d|-\d\d-\d\d)")
_ONE_CLAUSE = re.compile(r"\s+(?:clause|cl\.)\s*([1-9]\d*)(?![\w(]|\s*[-/]\s*\d)", re.IGNORECASE)
_CLAUSES = re.compile(r"\s+" + _QUALIFIER, re.IGNORECASE)
_NEXT = re.compile(r"(\s*,\s*and\s+|\s*,\s*|\s+and\s+|\s*[/&+]\s*|-)(?=\d+(?P<own>\s+" + _QUALIFIER + r")?)", re.IGNORECASE)
_LEFT = re.compile(
    r"\b(?:Decisions?[\s-]+#?|dec[-:])\d[\w.-]*|\botl-\d+(?:#c\d+)?(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*[/&+]\s*)\d+\b(?!-\d)"
)


def _run(text: str, at: int, many: bool, grammar: re.Pattern[str]) -> tuple[str, int] | None:
    """The ids from the number at `at` through the last one its list holds, and where that list ends."""
    out = ""
    while found := _NUMBER.match(text, at):
        clause = _ONE_CLAUSE.match(text, found.end())
        spelled = f"otl-{int(found[1]):03d}" + (f"#c{int(clause[1])}" if clause else "")
        out += str(parse_decision_id(spelled, grammar=grammar))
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


def by_otl_id(text: str, *, grammar: re.Pattern[str] | None = None) -> str:
    """The text with each citation as its otl id. A caller with many texts passes the grammar, which is otherwise read here."""
    ids = grammar if grammar is not None else load_id_grammar()
    out, at = "", 0
    for seed in _SEED.finditer(text):
        run = _run(text, seed.end(), bool(seed["many"]), ids) if seed.start() >= at else None
        if run:
            out, at = out + text[at : seed.start()] + run[0], run[1]
    return out + text[at:]


def unread_citations(text: str) -> list[str]:
    """What still looks like a citation of a decision and has no otl form."""
    return _LEFT.findall(text)
