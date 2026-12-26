"""A superset RE2 pattern of a mask profile, derived from the class rows (Decision 239 cl.2; rec-6276).

superset_pattern(profile) matches every text mask(text, profile) would change, so a row it does not match can be searched
without being masked first. It parses each class row's own pattern, drops zero-width assertions (lookarounds, word
boundaries) and repeat upper bounds, widens \\d and \\s to the sets Python's re matches and, under IGNORECASE, adds the two
code points Python folds to i that RE2 does not. Every step only widens. A node type or character category outside the closed
list below raises, at call time and never at import.
"""

from __future__ import annotations

import functools
import re
import sys
from re import _constants as constants  # type: ignore[attr-defined]
from re import _parser as parser  # type: ignore[attr-defined]
from typing import Any

from src.sensitive_values.classes import CLASSES
from src.sensitive_values.profiles import PROFILES

_EXTRA_I = (0x130, 0x131)  # U+0130 and U+0131: Python's re folds them to i, RE2's (?i) does not
_I_CODES = (ord("I"), ord("i"))
_BOUNDARIES = (constants.AT_BOUNDARY, constants.AT_NON_BOUNDARY)
_CATEGORY_PATTERNS = {constants.CATEGORY_DIGIT: r"\d", constants.CATEGORY_SPACE: r"\s"}


class GateError(ValueError):
    """A class pattern holds a construct the derivation does not know, so no superset can be promised."""


def _code(value: int) -> str:
    return f"\\x{{{value:x}}}"


@functools.cache
def _category_ranges(category: Any) -> str:
    """The code point ranges Python's re matches for one category, as RE2 class items."""
    if category not in _CATEGORY_PATTERNS:
        raise GateError(f"unsupported character category {category}")
    every = "".join(chr(c) for c in range(sys.maxunicode + 1) if not 0xD800 <= c <= 0xDFFF)
    codes = [ord(c) for c in re.findall(_CATEGORY_PATTERNS[category], every)]
    ranges: list[list[int]] = []
    for code in codes:
        if ranges and code == ranges[-1][1] + 1:
            ranges[-1][1] = code
        else:
            ranges.append([code, code])
    return "".join(_code(low) if low == high else f"{_code(low)}-{_code(high)}" for low, high in ranges)


def _class(items: list[tuple[Any, Any]], ignore_case: bool) -> str:
    negated = bool(items) and items[0][0] is constants.NEGATE
    out = []
    holds_i = False
    for op, value in items[1:] if negated else items:
        if op is constants.LITERAL:
            out.append(_code(value))
            holds_i = holds_i or value in _I_CODES
        elif op is constants.RANGE:
            out.append(f"{_code(value[0])}-{_code(value[1])}")
            holds_i = holds_i or any(value[0] <= code <= value[1] for code in _I_CODES)
        elif op is constants.CATEGORY:
            out.append(_category_ranges(value))
        else:
            raise GateError(f"unsupported class item {op}")
    # widening a negated class would narrow it, so only a positive one takes the two extra code points
    if ignore_case and holds_i and not negated:
        out.extend(_code(code) for code in _EXTRA_I)
    return f"[{'^' if negated else ''}{''.join(out)}]"


def _walk(tree: Any, ignore_case: bool) -> str:
    out = []
    for op, value in tree:
        if op is constants.LITERAL:
            out.append(_class([(op, value)], ignore_case) if ignore_case and value in _I_CODES else _code(value))
        elif op is constants.NOT_LITERAL:
            out.append(f"[^{_code(value)}]")
        elif op is constants.IN:
            out.append(_class(value, ignore_case))
        elif op in (constants.ASSERT, constants.ASSERT_NOT) or (op is constants.AT and value in _BOUNDARIES):
            continue
        elif op is constants.SUBPATTERN:
            _group, add_flags, del_flags, sub = value
            if add_flags or del_flags:
                raise GateError("unsupported inline flags")
            out.append(f"(?:{_walk(sub, ignore_case)})")
        elif op is constants.BRANCH:
            out.append(f"(?:{'|'.join(_walk(branch, ignore_case) for branch in value[1])})")
        elif op is constants.MAX_REPEAT:
            low, _high, sub = value
            repeat = "*" if low == 0 else "+" if low == 1 else f"{{{low},}}"
            out.append(f"(?:{_walk(sub, ignore_case)}){repeat}")
        else:
            raise GateError(f"unsupported node {op}")
    return "".join(out)


def class_pattern(pattern: str, flags: int) -> str:
    """One class row's superset, wrapped in its own group with its own case flag."""
    if flags & ~re.IGNORECASE:
        raise GateError("unsupported class flags")
    ignore_case = bool(flags & re.IGNORECASE)
    body = _walk(parser.parse(pattern, flags), ignore_case)
    return f"(?i:{body})" if ignore_case else f"(?:{body})"


@functools.cache
def superset_pattern(profile: str) -> str:
    """One RE2 pattern matching every text *profile* would change (cached; raises GateError for an unknown construct)."""
    return "|".join(class_pattern(CLASSES[cid].pattern, CLASSES[cid].flags) for cid in PROFILES[profile])
