"""The one list of change-surface API statuses retried as transient (rec-6239, Decision 301 cl.4).

Imports only stdlib, yaml and scripts.paths, so the pyyaml-only notice-digest job can import it. Reads nothing at import.
"""

from __future__ import annotations

import functools
from pathlib import Path

import yaml

from scripts.paths import role

_KEY = "transient_statuses"


@functools.cache
def transient_statuses(adapter: str) -> frozenset[int]:
    """The statuses an adapter's API callers retry as transient, from the transient_statuses role."""
    return _load(role("transient_statuses"), adapter)


def _load(path: Path, adapter: str) -> frozenset[int]:
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{path}: unreadable transient status registry ({type(exc).__name__})") from None
    block = doc.get(adapter) if isinstance(doc, dict) else None
    if not isinstance(block, dict):
        raise ValueError(f"{path}: no adapter {adapter!r}")
    values = block.get(_KEY)
    if not isinstance(values, list) or not values:
        raise ValueError(f"{path}: {adapter}.{_KEY} must be a non-empty list")
    for value in values:
        if type(value) is not int or not 400 <= value <= 599:
            raise ValueError(f"{path}: {adapter}.{_KEY} holds {value!r}, not an int status in 400-599")
    return frozenset(values)
