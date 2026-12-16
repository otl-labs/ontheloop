"""Plan-amendment loosening detector (rec-6252): pure, no I/O, base-vs-head derived (Decision 187 cl.1).

A plan amendment that defers a carried verification step until after the merge, raises or drops its
after_merge_due_days, or deletes it loosens an assertion the critiqued plan already carried (Decision 235 cl.1).
`plan_step_candidates` lists each such step as a (path, node, detail) tuple for find_candidates.
"""

from __future__ import annotations

from typing import Any, Callable

import yaml

from scripts.checks._common import PLAN_PATH_RE

ReadFn = Callable[[str], "str | None"]

_UNPARSEABLE = "unparseable"


class _Unparseable(Exception):
    pass


def _step_id(value: Any) -> str:
    try:
        return str(int(value))
    except (TypeError, ValueError) as exc:
        raise _Unparseable from exc


def _steps(text: str) -> dict[str, dict]:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise _Unparseable from exc
    if not isinstance(doc, dict):
        raise _Unparseable
    plan = doc.get("verification_plan")
    if plan is None:
        return {}
    if not isinstance(plan, list):
        raise _Unparseable
    return {_step_id(s["step"]): s for s in plan if isinstance(s, dict) and "step" in s}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _details(base: dict, head: dict | None) -> list[str]:
    if head is None:
        return ["deleted"]
    base_after, head_after = base.get("after_merge") is True, head.get("after_merge") is True
    if head_after and not base_after:
        return ["deferred after merge"]
    if head_after and base_after and _is_int(base.get("after_merge_due_days")):
        before, after = base["after_merge_due_days"], head.get("after_merge_due_days")
        if after is None or (_is_int(after) and after > before):
            return [f"due days {before} -> {'none' if after is None else after}"]
    return []


def plan_step_candidates(changed: list[tuple[str, str]], read_base: ReadFn, read_head: ReadFn) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for path in sorted({p for s, p in changed if s == "M" and PLAN_PATH_RE.match(p)}):
        base_text, head_text = read_base(path), read_head(path)
        if base_text is None or head_text is None:
            continue
        try:
            base_steps, head_steps = _steps(base_text), _steps(head_text)
        except _Unparseable:
            found.append((path, "plan", _UNPARSEABLE))
            continue
        for sid, base_step in base_steps.items():
            details = _details(base_step, head_steps.get(sid))
            if details:
                found.append((path, f"step-{sid}", "; ".join(details)))
    return found
