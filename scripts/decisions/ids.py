"""The one decision id parser, built on decision-entry.yaml id_grammar (rec-5823; otl-294#c7).

parse_decision_id reads an id and is legal in every repository. authored_decision_id is for a field in which a project
writes its own decision's id: it refuses an otl id unless the caller states it runs upstream (otl-294#c3).
legacy=True also reads the older dec forms this repository carries (otl-294#c4); an otl id has none.
A reader that finds an id inside its own grammar builds that grammar from DEC_ID_TEXT and reads the number with
dec_number, so no other shipping module spells the form (validate_decision_id_patterns).
Nothing here reads a file at import.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path

import yaml

from scripts.paths import contract_schema
from src.decision_id import DEC_ID_TEXT as DEC_ID_TEXT

GRAMMAR_CONTRACT = "decision-entry.yaml"
_GROUPS = frozenset({"issuer", "number", "clause"})
_LEGACY = re.compile(r"(?:dec[-:]|Decision )0*(?P<number>[1-9][0-9]*)")


class IdGrammarError(ValueError):
    """id_grammar cannot be used; the message is the reason alone."""


class BadDecisionId(ValueError):
    """The text is not a decision id, or names an issuer this repository may not author."""


@dataclass(frozen=True)
class DecisionId:
    issuer: str
    number: int
    clause: int | None = None

    def __str__(self) -> str:
        return f"{self.issuer}-{self.number:03d}" + (f"#c{self.clause}" if self.clause is not None else "")


def load_id_grammar(source: Path | Traversable | None = None) -> re.Pattern[str]:
    """The compiled id_grammar.pattern of source, or of the release's own contract."""
    target = source if source is not None else contract_schema(GRAMMAR_CONTRACT)
    try:
        pattern = re.compile(yaml.safe_load(target.read_text(encoding="utf-8"))["id_grammar"]["pattern"])
    except (OSError, UnicodeError, yaml.YAMLError, KeyError, TypeError, re.error) as exc:
        raise IdGrammarError(type(exc).__name__) from exc
    if missing := sorted(_GROUPS - set(pattern.groupindex)):
        raise IdGrammarError(f"the pattern names no {', '.join(missing)} group")
    return pattern


def parse_decision_id(raw: str, *, grammar: re.Pattern[str] | None = None, legacy: bool = False) -> DecisionId:
    """The id raw spells; raises BadDecisionId. grammar defaults to the release's own, read on each call."""
    pattern = grammar if grammar is not None else load_id_grammar()
    if match := pattern.fullmatch(raw):
        clause = match["clause"]
        try:
            return DecisionId(match["issuer"], int(match["number"]), int(clause) if clause else None)
        except (TypeError, ValueError) as exc:
            raise BadDecisionId(f"{raw!r} has a number or clause that is not digits") from exc
    if legacy and (match := _LEGACY.fullmatch(raw)):
        return DecisionId("dec", int(match["number"]))
    raise BadDecisionId(f"{raw!r} does not match id_grammar.pattern")


def decision_number(ref: str, *, grammar: re.Pattern[str] | None = None) -> int | None:
    """The number of a whole decision's id, or None when ref is not one; a caller with many refs loads grammar once."""
    try:
        found = parse_decision_id(ref, grammar=grammar)
    except BadDecisionId:
        return None
    return found.number if found.clause is None else None


def dec_number(text: str) -> int | None:
    """The number of a dec id in any form this repository carries, or None; reads no grammar file and never raises."""
    match = _LEGACY.fullmatch(text)
    return int(match["number"]) if match else None


def authored_decision_id(
    raw: str, *, upstream: bool, grammar: re.Pattern[str] | None = None, legacy: bool = False
) -> DecisionId:
    """parse_decision_id for the id of a decision this project writes; upstream has no default, so no caller guesses."""
    found = parse_decision_id(raw, grammar=grammar, legacy=legacy)
    if found.issuer == "otl" and not upstream:
        raise BadDecisionId(f"{raw!r} is an On The Loop id; this project's own decisions take dec ids")
    return found
