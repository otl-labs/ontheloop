"""The source registry's closable probes, the quote-aware command split they are matched with, and the one test for a
command segment that runs pytest itself."""

from __future__ import annotations

import re
import shlex
from contextlib import suppress
from typing import Iterable, Optional

CONTROL_OPERATORS = frozenset({"&&", "||", "|", ";"})
ASSERT_FLAG_RE = re.compile(r"^--assert-[\w-]+$")
_PYTHON_RE = re.compile(r"^(?:python|python3(?:\.\d+)?|venv-python)$")


def control_segments(cmd: str) -> list[list[str]]:
    """Quote-aware split of `cmd` into argv-token segments on shell control operators (&&, ||,
    |, ;), via shlex(posix=True, punctuation_chars=True) -- quoted content (a grep pattern
    containing a literal '|', for instance) is never mistaken for a control operator, unlike a
    naive str.split("|"). Returns [] on an unparseable (e.g. unbalanced-quote) command, never
    raises."""
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return []
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in CONTROL_OPERATORS:
            if current:
                segments.append(current)
            current = []
        else:
            current.append(token)
    if current:
        segments.append(current)
    return segments


def pytest_in_command_position(tokens: list[str]) -> bool:
    """True when the segment's command is pytest: `pytest` leads it, or a Python interpreter's `-m pytest` does."""
    if not tokens:
        return False
    head = tokens[0].rsplit("/", 1)[-1]
    return head == "pytest" or (bool(_PYTHON_RE.match(head)) and tokens[1:3] == ["-m", "pytest"])


def registered_probe_error(probe: object) -> Optional[str]:
    """None when `probe` is a registrable closable probe (a non-empty str that is exactly one control segment
    carrying an --assert-<name> token); else a one-line reason."""
    if not isinstance(probe, str):
        return f"probe is not a string ({type(probe).__name__})"
    if not probe.strip():
        return "probe is empty"
    segments = control_segments(probe)
    if len(segments) != 1:
        return "probe must be exactly one command segment"
    if not any(ASSERT_FLAG_RE.match(t) for t in segments[0]):
        return "probe carries no --assert-<name> token"
    return None


def probe_assert_tokens(probe: str) -> frozenset[str]:
    """The --assert-<name> tokens of a well-formed probe's one control segment."""
    return frozenset(t for t in control_segments(probe)[0] if ASSERT_FLAG_RE.match(t))


def _entry_list(source: str, key: str) -> list[object]:
    from scripts.ops_portal.rec_write_guidance import load_source_registry

    for entry in load_source_registry():
        if entry.get("canonical_id") == source:
            value = entry.get(key)
            return value if isinstance(value, list) else []
    return []


def _registered_probes(source: str) -> tuple[str, ...]:
    return tuple(
        p for p in _entry_list(source, "acceptance_probes") if isinstance(p, str) and registered_probe_error(p) is None
    )


def _probe_carrying(probes: Iterable[str], source: str, assert_token: str) -> str:
    matches = [p for p in probes if assert_token in control_segments(p)[0]]
    if len(matches) != 1:
        raise ValueError(
            f"registered_probe: source {source!r} has {len(matches)} registered probe(s) carrying {assert_token!r}, expected 1"
        )
    return matches[0]


def registered_probe(source: str, assert_token: str) -> str:
    """The one registered probe of `source` whose single control segment carries `assert_token` as a whole token.
    Raises ValueError (naming source, token and match count) unless exactly one matches; never a fallback."""
    return _probe_carrying(_registered_probes(source), source, assert_token)


def _starts_with(cmd: str, prefixes: Iterable[list[str]]) -> bool:
    segments = control_segments(cmd)
    return len(segments) == 1 and any(segments[0][: len(prefix)] == prefix for prefix in prefixes)


def starts_with_registered_probe(cmd: str, source: str) -> bool:
    return _starts_with(cmd, (control_segments(probe)[0] for probe in _registered_probes(source)))


def monitor_closes_prefix(probes: Iterable[str], source: str, item: object) -> list[str]:
    """The argv tokens one monitor_closes item of `source` stands for: the one of `probes` that carries the item's first
    token, then the item's own arguments. Raises ValueError when the item is no string or names no single probe."""
    if not isinstance(item, str) or not item.split():
        raise ValueError(f"monitor_closes item {item!r} is not a non-empty string")
    token, *arguments = item.split()
    return control_segments(_probe_carrying(probes, source, token))[0] + arguments


def starts_with_monitor_closed_probe(cmd: str, source: str) -> bool:
    """True when `cmd` starts with a registered probe that the registry says a monitor closes for `source`. An item that
    names no probe accepts nothing; check_source_registry fails on it."""
    probes, prefixes = _registered_probes(source), []
    for item in _entry_list(source, "monitor_closes"):
        with suppress(ValueError):
            prefixes.append(monitor_closes_prefix(probes, source, item))
    return _starts_with(cmd, prefixes)
