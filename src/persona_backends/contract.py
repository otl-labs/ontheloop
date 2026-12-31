"""Load a persona contract and its rendered prompt for the litellm backend."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

BUILT = frozenset({"read_input", "warehouse_read", "read_tree"})
TREE_NAMES = ("head", "main")
_READ_TREE_KEYS = ("max_calls", "max_read_bytes", "max_search_results", "max_total_bytes")
_BUDGET_KEYS = ("max_turns", "max_wall_clock_seconds", "max_revisions")
_WRAP_UP_KEYS = ("notice_turns_left", "stop_tools_turns_left")
_WHOLE_READS_KEYS = ("blob", "headings", "verdicts")


class RunRefused(Exception):
    """The run cannot start: an unbuilt capability, a bad hash, an unsupported backend or workspace."""


@dataclass(frozen=True)
class LoadedContract:
    persona: str
    contract_version: int
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    capabilities: tuple[str, ...]
    max_turns: int
    max_wall_clock_seconds: int
    max_revisions: int
    failure_ids: tuple[str, ...]
    prompt: str
    prompt_sha256: str
    blob_names: tuple[str, ...]
    warehouse_verbs: tuple[str, ...] = ()
    verdict_consistency: dict[str, Any] | None = None
    trees: tuple[str, ...] = ()
    read_tree_budget: dict[str, int] | None = None
    wrap_up: tuple[int, int] | None = None
    whole_reads: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = ()


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def wrap_up_problem(budget: dict[str, Any], max_turns: int) -> str | None:
    """None when budget carries no wrap_up key or a well-formed one; else the refusal text (loader and check share it)."""
    if "wrap_up" not in budget:
        return None
    raw = budget["wrap_up"]
    if not isinstance(raw, dict) or set(raw) != set(_WRAP_UP_KEYS):
        return "budget.wrap_up must be a mapping of exactly notice_turns_left and stop_tools_turns_left"
    notice, stop = raw["notice_turns_left"], raw["stop_tools_turns_left"]
    if not (_positive_int(notice) and _positive_int(stop)):
        return "budget.wrap_up values must be positive integers"
    if not stop < notice < max_turns:
        return "budget.wrap_up needs stop_tools_turns_left < notice_turns_left < max_turns"
    return None


def _whole_reads_row_problem(row: Any, capabilities: list[Any], enum: list[Any]) -> str | None:
    if not isinstance(row, dict) or set(row) != set(_WHOLE_READS_KEYS):
        return "each budget.whole_reads row must be a mapping of exactly blob, headings and verdicts"
    blob, headings, verdicts = row["blob"], row["headings"], row["verdicts"]
    if not isinstance(blob, str) or f"read_input:{blob}" not in capabilities:
        return f"budget.whole_reads blob {blob!r} is not named as read_input:<blob> in capabilities"
    if not isinstance(headings, list) or not headings or not all(isinstance(h, str) and h for h in headings):
        return f"budget.whole_reads headings of {blob} must be a non-empty list of non-empty strings"
    if not isinstance(verdicts, list) or not verdicts or not all(isinstance(v, str) and v in enum for v in verdicts):
        return f"budget.whole_reads verdicts of {blob} must be a non-empty list drawn from output_schema's verdict enum"
    return None


def whole_reads_problem(data: dict[str, Any]) -> str | None:
    """None when budget carries no whole_reads key or a well-formed one; else the refusal (loader and check share it)."""
    budget = data.get("budget")
    if not isinstance(budget, dict) or "whole_reads" not in budget:
        return None
    rows = budget["whole_reads"]
    if not isinstance(rows, list) or not rows:
        return "budget.whole_reads must be a non-empty list"
    capabilities = data.get("capabilities") or []
    properties = (data.get("output_schema") or {}).get("properties") or {}
    enum = (properties.get("verdict") or {}).get("enum") or []
    for row in rows:
        problem = _whole_reads_row_problem(row, capabilities, enum)
        if problem is not None:
            return problem
    blobs = [row["blob"] for row in rows]
    if len(blobs) != len(set(blobs)):
        return "budget.whole_reads names a blob more than once"
    failures = data.get("failure_outputs") or []
    if "changes_unread" not in [row.get("id") for row in failures if isinstance(row, dict)]:
        return "a contract with budget.whole_reads needs a changes_unread failure output"
    return None


def _integer(budget: dict[str, Any], key: str) -> int:
    value = budget.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise RunRefused(f"contract budget {key} is missing or not an integer")
    return value


def _rule_malformed(rule: Any) -> bool:
    def condition_ok(cond: Any) -> bool:
        if not isinstance(cond, dict) or not isinstance(cond.get("array"), str):
            return False
        if set(cond) == {"array"}:
            return True
        values = cond.get("in")
        return (
            set(cond) == {"array", "field", "in"}
            and isinstance(cond["field"], str)
            and isinstance(values, list)
            and bool(values)
            and all(isinstance(v, str) for v in values)
        )

    def case_ok(case: Any) -> bool:
        if not isinstance(case, dict) or set(case) != {"verdict", "any"} or not isinstance(case["verdict"], str):
            return False
        conditions = case["any"]
        return isinstance(conditions, list) and bool(conditions) and all(condition_ok(c) for c in conditions)

    if not isinstance(rule, dict) or set(rule) != {"cases", "otherwise"} or not isinstance(rule["otherwise"], str):
        return True
    cases = rule["cases"]
    return not (isinstance(cases, list) and bool(cases) and all(case_ok(c) for c in cases))


def _split_capabilities(capabilities: tuple[str, ...], properties: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    blobs: list[str] = []
    verbs: list[str] = []
    trees: list[str] = []
    for capability in capabilities:
        base, _, parameter = capability.partition(":")
        if base not in BUILT:
            raise RunRefused(f"capability {capability} is not built by the litellm backend")
        if base == "read_tree":
            if parameter not in TREE_NAMES:
                raise RunRefused(f"capability {capability} names no tree (head or main)")
            if parameter not in trees:
                trees.append(parameter)
            continue
        if base == "warehouse_read":
            if not parameter or parameter == "read_input":
                raise RunRefused(f"capability {capability} names no named read")
            if parameter not in verbs:
                verbs.append(parameter)
            continue
        if not parameter or parameter not in properties:
            raise RunRefused(f"capability {capability} names no blob of input_schema")
        blobs.append(parameter)
    return blobs, verbs, trees


def _read_tree_budget(data: dict[str, Any], trees: list[str], failure_ids: tuple[str, ...]) -> dict[str, int] | None:
    if not trees:
        return None
    raw = (data.get("budget") or {}).get("read_tree")
    if not isinstance(raw, dict):
        raise RunRefused("a contract naming read_tree needs budget.read_tree")
    values: dict[str, int] = {}
    for key in _READ_TREE_KEYS:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise RunRefused(f"budget.read_tree.{key} is missing or not a positive integer")
        values[key] = value
    if "review_incomplete" not in failure_ids:
        raise RunRefused("a contract naming read_tree needs a review_incomplete failure output")
    return values


def load(contract_path: Path) -> LoadedContract:
    try:
        data = yaml.safe_load(Path(contract_path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RunRefused(f"contract unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise RunRefused("contract is not a mapping")
    prompt_file = Path(contract_path).parent / "rendered" / f"{Path(contract_path).stem}.txt"
    try:
        prompt_bytes = prompt_file.read_bytes()
    except OSError as exc:
        raise RunRefused(f"rendered prompt unreadable: {exc}") from exc
    digest = hashlib.sha256(prompt_bytes).hexdigest()
    if digest != data.get("rendered_prompt_sha256"):
        raise RunRefused("rendered prompt does not match rendered_prompt_sha256")
    capabilities = tuple(str(item) for item in data.get("capabilities") or [])
    properties = (data.get("input_schema") or {}).get("properties") or {}
    blobs, verbs, trees = _split_capabilities(capabilities, properties)
    budget = data.get("budget") or {}
    values = {key: _integer(budget, key) for key in _BUDGET_KEYS}
    failure_ids = tuple(str(row["id"]) for row in data.get("failure_outputs") or [] if isinstance(row, dict) and "id" in row)
    read_tree_budget = _read_tree_budget(data, trees, failure_ids)
    problem = wrap_up_problem(budget, values["max_turns"])
    if problem is not None:
        raise RunRefused(problem)
    wrap_up = (
        (budget["wrap_up"]["notice_turns_left"], budget["wrap_up"]["stop_tools_turns_left"]) if "wrap_up" in budget else None
    )
    problem = whole_reads_problem(data)
    if problem is not None:
        raise RunRefused(problem)
    whole_reads = tuple(
        (row["blob"], tuple(row["headings"]), tuple(row["verdicts"])) for row in budget.get("whole_reads") or []
    )
    rule = data.get("verdict_consistency")
    if rule is not None and _rule_malformed(rule):
        raise RunRefused("verdict_consistency is malformed")
    return LoadedContract(
        persona=str(data.get("persona", "")),
        contract_version=int(data.get("contract_version", 0)),
        input_schema=data.get("input_schema") or {},
        output_schema=data.get("output_schema") or {},
        capabilities=capabilities,
        max_turns=values["max_turns"],
        max_wall_clock_seconds=values["max_wall_clock_seconds"],
        max_revisions=values["max_revisions"],
        failure_ids=failure_ids,
        prompt=prompt_bytes.decode("utf-8"),
        prompt_sha256=digest,
        blob_names=tuple(blobs),
        warehouse_verbs=tuple(verbs),
        verdict_consistency=rule,
        trees=tuple(trees),
        read_tree_budget=read_tree_budget,
        wrap_up=wrap_up,
        whole_reads=whole_reads,
    )
