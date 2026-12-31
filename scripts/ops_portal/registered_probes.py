"""The source registry's closable probes, looked up by source, and the one test for a command segment that runs pytest
itself. How a probe is read is src/row_rules/closure_record.py's."""

from __future__ import annotations

import re
from typing import Any

from src.row_rules import closure_record
from src.row_rules.closure_record import (  # noqa: F401 -- the rule's own names, kept importable here
    ASSERT_FLAG_RE,
    CONTROL_OPERATORS,
    control_segments,
    monitor_closes_prefix,
    registered_probe_error,
    starts_with_prefix,
)

_PYTHON_RE = re.compile(r"^(?:python|python3(?:\.\d+)?|venv-python)$")


def pytest_in_command_position(tokens: list[str]) -> bool:
    """True when the segment's command is pytest: `pytest` leads it, or a Python interpreter's `-m pytest` does."""
    if not tokens:
        return False
    head = tokens[0].rsplit("/", 1)[-1]
    return head == "pytest" or (bool(_PYTHON_RE.match(head)) and tokens[1:3] == ["-m", "pytest"])


def probe_assert_tokens(probe: str) -> frozenset[str]:
    """The --assert-<name> tokens of a well-formed probe's one control segment."""
    return frozenset(t for t in control_segments(probe)[0] if ASSERT_FLAG_RE.match(t))


def _entry(source: str) -> dict[str, Any]:
    from scripts.ops_portal.rec_write_guidance import load_source_registry

    return next((entry for entry in load_source_registry() if entry.get("canonical_id") == source), {})


def _registered_probes(source: str) -> tuple[str, ...]:
    return closure_record.closable_probes(_entry(source))


def registered_probe(source: str, assert_token: str) -> str:
    """The one registered probe of `source` whose single control segment carries `assert_token` as a whole token.
    Raises ValueError (naming source, token and match count) unless exactly one matches; never a fallback."""
    return closure_record.probe_carrying(_registered_probes(source), source, assert_token)


def starts_with_registered_probe(cmd: str, source: str) -> bool:
    return starts_with_prefix(cmd, (control_segments(probe)[0] for probe in _registered_probes(source)))


def monitor_closed_prefixes(source: str) -> list[list[str]]:
    """The argv prefixes the registry says a monitor closes for `source`."""
    return closure_record.monitor_closed_prefixes(_entry(source))
