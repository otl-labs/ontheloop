"""Which scope rows set off a registration rule of the plan obligation map (scripts/roadmap/plan_obligations.py).

A rule's trigger names a file_pattern and may name an action. It may also carry uncovered_by, and then a row counts only
when a listing in the repository does not cover its path yet:

    uncovered_by: {listing: <file>, entries: [<place>, ...], exact_only: <place>}

A place is dotted keys into the listing, `*` being every value of a mapping; it holds a mapping, read by its keys, or a
list. An entry ending in / covers all below it, any other entry the path it names. Below a folder that exact_only (optional)
lists, only a named path counts. A place that is not there is an error, so a renamed key never reads as an empty listing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

Hit = tuple[dict[str, str], re.Match[str]]


def uncovered_by_problems(trigger: Any) -> list[str]:
    """What is wrong with the shape of a trigger's uncovered_by; empty when it has none."""
    if not isinstance(trigger, dict) or "uncovered_by" not in trigger:
        return []
    spec = trigger["uncovered_by"]
    if not isinstance(spec, dict) or not {"listing", "entries"} <= set(spec) <= {"listing", "entries", "exact_only"}:
        return ["uncovered_by must be exactly listing and entries, plus optional exact_only"]
    entries = spec["entries"]
    if not isinstance(entries, list) or not entries:
        return ["uncovered_by entries must be a non-empty list"]
    if not all(isinstance(v, str) and v for v in (spec["listing"], *entries, spec.get("exact_only", "-"))):
        return ["uncovered_by listing, exact_only and each of entries must be a non-empty string"]
    return []


def _at(data: Any, place: str) -> set[str]:
    nodes = [data]
    for part in place.split("."):
        nodes = [value for node in nodes if isinstance(node, dict) for key, value in node.items() if part in ("*", key)]
    if not nodes or not all(isinstance(node, (dict, list)) for node in nodes):
        raise ValueError(f"no mapping or list at {place}")
    return {str(entry) for node in nodes for entry in node}


def _uncovered(paths: Iterable[str], spec: dict[str, Any], root: Path) -> set[str]:
    data = yaml.safe_load((root / spec["listing"]).read_text(encoding="utf-8"))
    entries = set().union(*(_at(data, place) for place in spec["entries"]))
    folders = tuple(e for e in entries if e.endswith("/"))
    exact_only = tuple(_at(data, spec["exact_only"])) if "exact_only" in spec else ()
    return {p for p in paths if p not in entries and (p.startswith(exact_only) or not p.startswith(folders))}


def _matches(compiled: re.Pattern[str], action: Any, scope: Iterable[Any]) -> list[Hit]:
    found: list[Hit] = []
    for row in scope:
        if not isinstance(row, dict) or not isinstance(row.get("file"), str):
            continue
        if action and row.get("action") != action:
            continue
        if match := compiled.match(row["file"]):
            found.append((row, match))
    return found


def hits(rule: dict[str, Any], scope: list[dict[str, str]], root: Path) -> tuple[list[Hit], list[str]]:
    """The scope rows that set the rule off, each with its pattern match, and why it cannot be evaluated.

    Never raises on a malformed rule, row or listing: a rule without a usable trigger sets nothing off, a row without a
    path is passed over, and a pattern too large to compile or a listing that cannot be read is a problem in the second list.
    """
    trigger = rule.get("trigger") if isinstance(rule, dict) else None
    if not isinstance(trigger, dict):
        return [], []
    pattern = trigger.get("file_pattern")
    if not isinstance(pattern, str) or not pattern:
        return [], []
    try:
        compiled = re.compile(pattern)
    except re.error:
        return [], []
    except (OverflowError, RecursionError) as exc:
        return [], [f"file_pattern is too large to compile: {exc}"]
    found = _matches(compiled, trigger.get("action"), scope)
    if not found or "uncovered_by" not in trigger:
        return found, []
    if problems := uncovered_by_problems(trigger):
        return [], problems
    spec = trigger["uncovered_by"]
    try:
        missing = _uncovered([row["file"] for row, _ in found], spec, root)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return [], [f"{spec['listing']} cannot be read as a listing: {exc}"]
    return [(row, m) for row, m in found if row["file"] in missing], []
