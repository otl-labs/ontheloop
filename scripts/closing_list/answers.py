"""The answer for each rec of a closing list, worked out by code from the reviewer's parts (recommendation-relevance.yaml
closing_list_answers).

The reviewer says what each rec asks for and quotes main; code checks the quotes. The reviewer's own answer can only keep a
rec open, and a passing closing test is never a reason to close one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.closing_list import evidence

CLOSE, NEEDS_NEW_TEST, STAYS_OPEN = "close", "needs_new_test", "stays_open"
Hits = dict[str, dict[str, tuple[int, str]]]


@dataclass(frozen=True)
class Answer:
    rec: str
    answer: str
    why: str


def _listed_text(row: dict[str, Any]) -> str:
    return "\n".join(str(row.get(k) or "") for k in ("title", "file", "context"))


def _shown(root: Path, listed: dict[str, Any], quotes: list[dict[str, Any]]) -> bool:
    """True when at least one quote is given and code finds every one, on main or in the other rec's text."""
    other = listed.get("other") or {}
    for quote in quotes:
        if quote["source"] == "main":
            if not evidence.quote_found(root, quote["path"], quote["line"], quote["quote"]):
                return False
        else:
            wanted = " ".join(quote["quote"].split())
            minimum = evidence.rules()["answers"]["evidence"]["min_quote_chars"]
            if len(wanted) < minimum or wanted not in " ".join(_listed_text(other).split()):
                return False
    return bool(quotes)


def _gone_problem(listed: dict[str, Any], judged: dict[str, Any], search: Callable[[list[str]], Hits]) -> str | None:
    """Why main may still hold the subject, or None when no file names it without an explanation."""
    text = _listed_text(listed)
    own = [t for t in judged["terms"] if t in text and len(t) >= evidence.rules()["answers"]["gone"]["min_term_chars"]]
    terms = [*evidence.terms_of(listed["title"], listed["file"], listed["context"]), *own]
    kept = evidence.counted(search([*terms, *evidence.other_forms(terms)]))
    if not kept.keys() & set(terms):
        return "its text holds no name that a search of main can look for"
    explained = {e["path"] for e in judged["explained"]}
    left = sorted({path for files in kept.values() for path in files} - explained)
    return f"main still names it in {left[0]}" + (f" and {len(left) - 1} more" if len(left) > 1 else "") if left else None


def answer(root: Path, listed: dict[str, Any], judged: dict[str, Any] | None, search: Callable[[list[str]], Hits]) -> Answer:
    rec = listed["id"]
    if judged is None:
        return Answer(rec, STAYS_OPEN, "the reviewer did not judge it exactly once")
    parts = judged["parts"]
    missing = [p for p in parts if p["state"] == "missing"]
    if missing:
        first = missing[0]["part"]
        if any(not p["test_needs_it"] for p in missing):
            first = next(p["part"] for p in missing if not p["test_needs_it"])
            return Answer(rec, NEEDS_NEW_TEST, f"missing, and its test passes without it: {first}")
        return Answer(rec, STAYS_OPEN, f"missing: {first}")
    if not parts:
        return Answer(rec, STAYS_OPEN, "the reviewer named no part")
    for part in parts:
        if part["state"] == "unsure":
            return Answer(rec, STAYS_OPEN, f"unsure: {part['part']}")
        if part["state"] == "met" and not _shown(root, listed, part["evidence"]):
            return Answer(rec, STAYS_OPEN, f"no quote that code can find: {part['part']}")
    if any(p["state"] == "gone" for p in parts):
        problem = _gone_problem(listed, judged, search)
        if problem:
            return Answer(rec, STAYS_OPEN, problem)
    if judged["answer"] != CLOSE:
        return Answer(rec, STAYS_OPEN, f"the reviewer would keep it open: {judged['note']}")
    return Answer(rec, CLOSE, f"all {len(parts)} parts shown")


def work_out(root: Path, doc: dict[str, Any], output: dict[str, Any]) -> list[Answer]:
    """One answer per listed rec, in the list's order; a row for a rec that is not listed is ignored."""
    rows: dict[str, list[dict[str, Any]]] = {}
    for row in output["recs"]:
        rows.setdefault(row["rec"], []).append(row)
    judged = {rec: found[0] if len(found) == 1 else None for rec, found in rows.items()}
    return [answer(root, r, judged.get(r["id"]), lambda terms: evidence.files_naming(root, terms)) for r in doc["recs"]]
