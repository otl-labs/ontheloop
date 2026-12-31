"""Literals a class pattern cannot match without, derived from the pattern itself (Decision 239 cl.2; rec-6638).

required_literals(pattern, flags) returns texts of which every match holds at least one, or None when the derivation finds
none; the caller then runs the pattern. It is computed from the class row's own pattern, so it cannot fall behind a pattern
change, and an unknown construct only ends a literal run, never adds one.
"""

from __future__ import annotations

import functools
import re
from itertools import product
from re import _constants as constants  # type: ignore[attr-defined]
from re import _parser as parser  # type: ignore[attr-defined]
from typing import Any

MAX_SET = 32
MIN_LEN = 3
_ASSERTIONS = (constants.ASSERT, constants.ASSERT_NOT, constants.AT)
# Python's re folds these to an ASCII letter; str.lower() keeps or lengthens the first three
_FOLDS = (("\u0130", "i"), ("\u0131", "i"), ("\u017f", "s"), ("\u212a", "k"))

_Texts = frozenset[str]


def fold(text: str) -> str:
    """*text* with every character Python's re folds to an ASCII letter replaced by that letter in lower case."""
    if not text.isascii():
        for char, letter in _FOLDS:
            text = text.replace(char, letter)
    return text.lower()


def _best(candidates: list[_Texts]) -> _Texts | None:
    usable = [texts for texts in candidates if texts and min(map(len, texts)) >= MIN_LEN]
    return max(usable, key=lambda texts: (min(map(len, texts)), -len(texts)), default=None)


def _node(op: Any, value: Any) -> tuple[_Texts | None, _Texts | None]:
    """(the exact texts one node matches, texts of which any match of it holds one); None where unknown."""
    if op is constants.LITERAL and value < 128:
        return frozenset({chr(value)}), None
    if op is constants.IN and len(value) <= 8 and all(kind is constants.LITERAL and code < 128 for kind, code in value):
        return frozenset(chr(code) for _kind, code in value), None
    if op is constants.SUBPATTERN and not (value[1] or value[2]):
        return _walk(value[3])
    if op is constants.BRANCH:
        parts = [_walk(branch) for branch in value[1]]
        exact = [part[0] for part in parts if part[0] is not None]
        needed = [part[1] for part in parts if part[1] is not None]
        return (
            frozenset().union(*exact) if len(exact) == len(parts) else None,
            frozenset().union(*needed) if len(needed) == len(parts) else None,
        )
    if op is constants.MAX_REPEAT:
        low, high, sub = value
        sub_exact, sub_needed = _walk(sub)
        if low == 0:
            return (sub_exact | {""} if high == 1 and sub_exact is not None else None), None
        return None, sub_needed or sub_exact
    return None, None


def _walk(tree: Any) -> tuple[_Texts | None, _Texts | None]:
    run: _Texts = frozenset({""})
    candidates: list[_Texts] = []
    whole = True
    for op, value in tree:
        if op in _ASSERTIONS:
            continue
        exact, needed = _node(op, value)
        if needed is not None:
            candidates.append(needed)
        if exact is not None and len(run) * len(exact) <= MAX_SET:
            run = frozenset(head + tail for head, tail in product(run, exact))
            continue
        whole = False
        candidates.append(run)
        run = exact if exact is not None else frozenset({""})
    candidates.append(run)
    return run if whole else None, _best(candidates)


@functools.cache
def required_literals(pattern: str, flags: int) -> tuple[str, ...] | None:
    """Texts of which every match of *pattern* holds one (lower case under IGNORECASE: search fold(text)), or None."""
    tree = parser.parse(pattern, flags)
    # an inline global flag is in the tree's flags but not in the row's, so the caller could not know to fold the text
    if flags & ~re.IGNORECASE or tree.state.flags & ~re.UNICODE != flags:
        return None
    needed = _walk(tree)[1]
    if needed is None:
        return None
    if flags & re.IGNORECASE:
        needed = frozenset(text.lower() for text in needed)
    return tuple(sorted(t for t in needed if not any(other != t and other in t for other in needed)))
