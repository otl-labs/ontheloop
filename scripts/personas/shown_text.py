"""Plain text for a check: the one place a string a reviewer wrote is made safe to show.

A check's summary and text are rendered as Markdown. span() shows one string as a code span and block() shows the
lines of a text after its machine lines as one code block, so nothing in them is formatted, linked or read as a
mention. machine_json() keeps a machine line's JSON inside its HTML comment.
"""

from __future__ import annotations

import json
from typing import Any

SPAN_LIMIT = 500
CUT_MARK = " [cut]"
CUT_LINE = "[cut at the text limit]"
MACHINE_PREFIX = "<!-- persona-verdict"
FENCE = "```"
FENCE_OPEN = FENCE + "text"


def one_line(value: str) -> str:
    return " ".join(value.replace("`", "'").split())


def span(value: str, limit: int = SPAN_LIMIT) -> str:
    """The string as one code span, cut to limit characters with a visible mark; empty when it holds nothing."""
    text = one_line(value)
    if not text:
        return ""
    if len(text) > limit:
        text = text[:limit] + CUT_MARK
    return f"`{text}`"


def machine_json(record: Any, **kwargs: Any) -> str:
    """JSON for a machine line: no < or >, so no value can end the comment that holds the line."""
    return json.dumps(record, **kwargs).replace("<", "\\u003c").replace(">", "\\u003e")


def block(text: str | None, limit: int) -> str | None:
    """The text with every line after its leading machine lines inside one code block, within limit characters."""
    if not text:
        return text
    lines = text.split("\n")
    head = 0
    while head < len(lines) and lines[head].startswith(MACHINE_PREFIX):
        head += 1
    rest = [line.replace("`", "'") for line in lines[head:]]
    if not rest:
        return text
    opened = [*lines[:head], FENCE_OPEN]
    whole = "\n".join([*opened, *rest, FENCE])
    if len(whole) <= limit:
        return whole
    room = limit - len("\n".join([*opened, CUT_LINE, FENCE]))
    kept: list[str] = []
    for line in rest:
        room -= len(line) + 1
        if room < 0:
            break
        kept.append(line)
    if len("\n".join([*opened, CUT_LINE, FENCE])) > limit:
        return "\n".join(lines[:head])
    return "\n".join([*opened, *kept, CUT_LINE, FENCE])
