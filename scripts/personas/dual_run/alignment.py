"""Pure alignment judgement for the decision_scout dual-run (rec-5993): what the in-session scout noted that the Actions lane
neither flagged nor cited, plus printed cite and uptake measures. No I/O."""

from __future__ import annotations

import re
from typing import Any

from scripts.personas.dual_run.judge import Finding, Review, decision_anchor, in_set
from scripts.personas.dual_run.registration import Row

_DEC_NUM = re.compile(r"^dec:(\d+)")
_LIST = re.compile(r"\bDecisions\s+(\d+(?:(?:\s*[,/]\s*|\s+and\s+|\s+)\d+)*)", re.IGNORECASE)


def _num(token: str) -> str | None:
    found = _DEC_NUM.match(token)
    return found.group(1) if found else None


def _cite_key(token: str) -> str:
    return _num(token) or token


def _targets(findings: tuple[Finding, ...], row: Row) -> list[str]:
    seen: dict[str, None] = {}
    for f in findings:
        if in_set(f, row.alignment_severities):
            target = decision_anchor(f)
            if target:
                seen[target] = None
    return list(seen)


def covered(target: str, actions: Review) -> bool:
    if any(decision_anchor(f) == target for f in actions.findings):
        return True
    number = _num(target)
    return number is not None and any(_num(c) == number for c in actions.cites)


def named(target: str, text: str) -> bool:
    number = _num(target)
    if number is not None:
        if re.search(rf"\bdec:{number}\b", text, re.IGNORECASE):
            return True
        if re.search(rf"\bDecision\s+{number}\b", text, re.IGNORECASE):
            return True
        return any(number in re.findall(r"\d+", m.group(1)) for m in _LIST.finditer(text))
    if target.startswith("roadmap:"):
        return re.search(rf"(?<![\w.-]){re.escape(target[len('roadmap:') :])}(?!\w)", text) is not None
    return False


def judge_alignment(
    in_session: Review, actions: Review, row: Row, plan_cites: tuple[str, ...] | None, final_plan_text: str | None
) -> dict[str, Any]:
    targets = _targets(in_session.findings, row)
    missed = [t for t in targets if not covered(t, actions)]
    ins = {_cite_key(c) for c in in_session.cites}
    acts = {_cite_key(c) for c in actions.cites}
    novel: int | None = None
    if plan_cites is not None:
        known = {_cite_key(c) for c in plan_cites}
        novel = len(acts - known)
    taken: int | None = None
    taken_covered: int | None = None
    if final_plan_text is not None:
        up = [t for t in targets if named(t, final_plan_text)]
        taken, taken_covered = len(up), sum(covered(t, actions) for t in up)
    return {
        "noted": len(targets),
        "missed_noted": len(missed),
        "cites_in": len(ins),
        "cites_kept": len(ins & acts),
        "novel_cites": novel,
        "taken_up": taken,
        "taken_up_covered": taken_covered,
    }


def _share(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def window_alignment(details: list[dict[str, Any] | None]) -> dict[str, Any]:
    rows = [d for d in details if d]
    noted_rows = [d for d in rows if d["noted"] > 0]
    missed = sum(d["missed_noted"] > 0 for d in rows)
    missed_of_noted = sum(d["missed_noted"] > 0 for d in noted_rows)
    cites_in = sum(d["cites_in"] for d in rows)
    novel_rows = [d for d in rows if d["novel_cites"] is not None]
    uptake = [d for d in rows if d["taken_up"] is not None]
    taken = sum(d["taken_up"] for d in uptake)
    return {
        "missed_noted_share": _share(missed, len(rows)),
        "missed_noted_share_noted": _share(missed_of_noted, len(noted_rows)),
        "cite_retention": _share(sum(d["cites_kept"] for d in rows), cites_in),
        "actions_novel_cites": {
            "total": sum(d["novel_cites"] for d in novel_rows),
            "inputs": sum(d["novel_cites"] > 0 for d in novel_rows),
        },
        "uptake_coverage": _share(sum(d["taken_up_covered"] for d in uptake), taken),
        "denominators": {
            "paired": len(rows),
            "noted": len(noted_rows),
            "cites_in": cites_in,
            "novel_inputs": len(novel_rows),
            "taken_up": taken,
        },
    }
