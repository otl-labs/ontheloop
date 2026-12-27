"""The comment written directly above a contract key: where a contract that ships names its owning recs (rec-6739)."""

from __future__ import annotations

import yaml


def comment_above(text: str, *keys: str) -> str:
    """The unbroken block of comment lines above the key that `keys` leads to, joined to one line; "" when there is none."""
    node, line = yaml.compose(text, Loader=yaml.SafeLoader), 0
    for key in keys:
        found = [(k, v) for k, v in node.value if k.value == key]
        if not found:
            raise KeyError(".".join(keys))
        line, node = found[0][0].start_mark.line, found[0][1]
    block: list[str] = []
    for raw in reversed(text.splitlines()[:line]):
        if not raw.lstrip().startswith("#"):
            break
        block.insert(0, raw.strip().removeprefix("#").strip())
    return " ".join(block)
