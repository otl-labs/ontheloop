"""Fail an added pipeline plan that carries no item_outcomes ledger (Decisions 298 and 299; rec-5990).

The trigger legs and grammar live in docs/contracts/item-outcomes.yaml; per-key shape rules stay with the PlanDocument
model (scripts/roadmap/plan_item_outcomes.py).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.paths import role

_CONTRACT_NAME = "item-outcomes.yaml"
_WORKFLOWS = ".github" + "/workflows"
_GLOB_CHARS = ("*", "?", "[")
_LEG_EVENTS = ("schedule", "workflow_run")


def _normalise(path: str) -> str:
    return os.path.normpath(path.replace("\\", "/")).replace("\\", "/")


def _contract_path(plans_dir: Path) -> Path:
    return plans_dir.parent / "contracts" / _CONTRACT_NAME


def _load_patterns(plans_dir: Path) -> tuple[re.Pattern[str], re.Pattern[str]] | str:
    """Both trigger patterns compiled, or one failure string naming the unreadable contract or bad key."""
    try:
        data = yaml.safe_load(_contract_path(plans_dir).read_text(encoding="utf-8"))
        trigger = data["trigger"]
    except Exception as exc:  # noqa: BLE001 -- any read or shape error is a failure verdict
        return f"{_CONTRACT_NAME}: unreadable ({type(exc).__name__}: {exc})"
    compiled: list[re.Pattern[str]] = []
    for key, flags in (("workflow_file_pattern", 0), ("purpose_pattern", re.IGNORECASE)):
        value = trigger.get(key) if isinstance(trigger, dict) else None
        if not isinstance(value, str):
            return f"{_CONTRACT_NAME}: trigger.{key} is missing or not a string"
        try:
            compiled.append(re.compile(value, flags))
        except re.error as exc:
            return f"{_CONTRACT_NAME}: trigger.{key} does not compile ({exc})"
    return compiled[0], compiled[1]


def _events(on_value: Any) -> set[str] | None:
    if isinstance(on_value, str):
        return {on_value}
    if isinstance(on_value, list):
        return {str(item) for item in on_value}
    if isinstance(on_value, dict):
        return {str(key) for key in on_value}
    return None


def _workflow_failure(path: Path, rel: str) -> tuple[bool, str | None]:
    """(has a schedule or workflow_run event, failure text when the workflow cannot be read as one)."""
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return False, f"{rel} is absent or unparseable on the checked tree ({type(exc).__name__})"
    if not isinstance(doc, dict) or not doc:
        return False, f"{rel} parses to an empty or non-mapping document"
    if "on" not in doc and True not in doc:
        return False, f"{rel} has no on key"
    events = _events(doc["on"] if "on" in doc else doc[True])
    if events is None:
        return False, f"{rel} has an on value that is null or not a string, list or mapping"
    return bool(events & set(_LEG_EVENTS)), None


def plan_needs_ledger(
    doc: Any, root: Path, patterns: tuple[re.Pattern[str], re.Pattern[str]] | None = None, plans_dir: Path | None = None
) -> str | None:
    """The first scope row that obliges doc to carry item_outcomes (or a bad input), else None. Never raises on input."""
    if patterns is None:
        loaded = _load_patterns(plans_dir if plans_dir is not None else role("plans"))
        if isinstance(loaded, str):
            return loaded
        patterns = loaded
    file_re, purpose_re = patterns
    for row in doc.scope:
        rel = _normalise(row.file)
        under = rel == _WORKFLOWS or rel.startswith(_WORKFLOWS + "/")
        is_file = bool(file_re.match(rel))
        if under and (not is_file or any(ch in rel for ch in _GLOB_CHARS)):
            return f"leg c: scope row {row.file!r} names a workflow path that is not one file"
        if not is_file:
            continue
        named = bool(purpose_re.search(row.purpose))
        if row.action == "Create" and named:
            return f"leg a: scope row {row.file!r} creates a scheduled or workflow_run pipeline"
        if row.action in ("Modify", "Delete"):
            if named:
                return f"leg b: scope row {row.file!r} {row.action.lower()}s a pipeline named by its purpose"
            has_event, failure = _workflow_failure(root / rel, rel)
            if failure:
                return f"leg b: scope row {row.file!r}: {failure}"
            if has_event:
                return f"leg b: scope row {row.file!r} {row.action.lower()}s a workflow with a schedule or workflow_run event"
    return None


def _ledger_failures(name: str, doc: Any) -> list[str]:
    ledger = doc.item_outcomes
    if ledger is None or not ledger.pipeline:
        return []
    steps = {step.step: step for step in doc.verification_plan}
    out: list[str] = []
    reconcile = steps.get(ledger.reconcile_step)
    if reconcile is None:
        out.append(f"{name}: item_outcomes.reconcile_step {ledger.reconcile_step} names no verification_plan step")
    elif not reconcile.after_merge:
        out.append(f"{name}: item_outcomes.reconcile_step {ledger.reconcile_step} is not an after_merge step")
    for outcome in ledger.outcomes:
        if outcome.bound is not None and outcome.bound.failing_step not in steps:
            out.append(
                f"{name}: item_outcomes bound.failing_step {outcome.bound.failing_step} names no verification_plan step"
            )
    return out


@registry.register("validate_plan_item_outcomes", owner="platform")
def validate_plan_item_outcomes(
    failed: list[str],
    *,
    plans_dir: Path | None = None,
    added_plan_names: set[str] | None = None,
    root: Path | None = None,
) -> None:
    """Fail an added IMPLEMENTATION plan that trips a trigger leg without item_outcomes, and a malformed ledger link."""
    print("\n=== Plan item-outcome ledger ===")
    root = root if root is not None else _common.ROOT
    target = plans_dir if plans_dir is not None else role("plans")
    unresolved_base = False
    if added_plan_names is None:
        unresolved_base = _common.status_diff_base(root) is None
        added_plan_names = set() if unresolved_base else _added_names(root)
    root_str = str(_common.ROOT)
    injected = root_str not in sys.path
    if injected:
        sys.path.insert(0, root_str)
    try:
        from scripts.roadmap.plan_document import load  # noqa: PLC0415

        patterns = _load_patterns(target)
        errors: list[str] = [patterns] if isinstance(patterns, str) else []
        examined = 0
        for path in sorted(target.glob("PLAN-*.yaml")):
            added = path.name in added_plan_names
            if not added and "item_outcomes:" not in path.read_text(encoding="utf-8"):
                continue
            try:
                doc = load(path)
            except Exception:  # noqa: BLE001 -- validate_plan_documents owns parse failures
                continue
            errors.extend(_ledger_failures(path.name, doc))
            if not added or doc.plan_type != "IMPLEMENTATION":
                continue
            examined += 1
            if doc.item_outcomes is not None:
                continue
            reason = None if isinstance(patterns, str) else plan_needs_ledger(doc, root, patterns)
            if reason:
                errors.append(f"{path.name}: no item_outcomes ledger ({reason}); read the {_CONTRACT_NAME} contract")
    finally:
        if injected and root_str in sys.path:
            sys.path.remove(root_str)
    if errors:
        for err in errors:
            print(f"  FAIL: {err}")
        failed.extend(f"validate_plan_item_outcomes: {err}" for err in errors)
        return
    if unresolved_base:
        registry.skipped("diff base unresolved: added plans cannot be listed")
        print("  SKIP: diff base unresolved.")
        return
    registry.examined(examined, unit="added plans")
    print(f"  PASS: {examined} added plan(s) examined.")


def _added_names(root: Path) -> set[str]:
    return {
        Path(path).name
        for status, path in _common.get_status_aware_diff(root)
        if status in ("A", "??") and _common.PLAN_PATH_RE.match(path)
    }
