"""REPORT.md of the disposition pass: headline, gate counts, repeat diagnostic, strengths inputs (rec-5994)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.personas.disposition.derive import UNCHECKED, decisions, judgement
from scripts.personas.disposition.gate import MARKS, PERSONAS, mark_of, read_json, require_gate, row_of

KINDS = ("break", "divergent_high", "under_graded", "actions_only_high")
UNCHECKED_LABEL = "unchecked: evidence outside the repository"
LABEL = "single blind judge (Sonnet 5.5 for plan_critic, Opus 5.5 for code_reviewer), no human gate"
DEVELOPMENT = "2026-12-04 development (earlier rubric, no evidence gate): llm_repeat agreement 0.20 on 20 claims, FAIL"


def headline(directory: Path, persona: str, root: Path) -> dict[str, dict[str, int]]:
    """Per kind, every erring_lane value, undecided reason, excluded, open and already_recorded; each row sums to its items."""
    rows: dict[str, dict[str, int]] = {k: {} for k in KINDS}
    for item, decision, _box in decisions(directory, persona, root):
        label = (
            item["status"]
            if decision is None
            else f"undecided {decision.reason}"
            if decision.reason
            else str(decision.erring_lane)
        )
        row = rows.setdefault(item["kind"], {})
        row[label] = row.get(label, 0) + 1
    return rows


def repeat_diagnostic(directory: Path, root: Path) -> dict[str, Any]:
    """Per-class agreement of a same-model re-judge of the decisive sample; report-only, never authorizes records."""
    path = directory / "repeat-sample.json"
    sample = read_json(path) if path.exists() else []
    classes: dict[str, list[int]] = {m: [0, 0] for m in MARKS}
    rows = {p: row_of(root, p) for p in PERSONAS}
    for e in sample:
        first = ((judgement(directory, e["persona"], e["input"]) or {}).get("claims") or {}).get(e["claim_id"])
        again = ((judgement(directory, e["persona"], e["input"], "judgements-repeat") or {}).get("claims") or {}).get(
            e["claim_id"]
        )
        if first is None or again is None:
            continue
        klass = mark_of(first, rows[e["persona"]])
        classes[klass][0] += 1
        classes[klass][1] += klass == mark_of(again, rows[e["persona"]])
    total = sum(n for n, _ in classes.values())
    agree = sum(a for _, a in classes.values())
    return {"judged": total, "agree": agree, "classes": classes}


def _card(directory: Path, persona: str, input_id: str, claim_id: str) -> dict[str, Any]:
    path = directory / "cards" / persona / f"{input_id}.json"
    if not path.exists():
        return {}
    return next((c for c in read_json(path)["cards"] if c["claim_id"] == claim_id), {})


def report(directory: Path, root: Path) -> str:
    """Write and return REPORT.md; refuses without a fresh PASS gate."""
    gate_doc = require_gate(directory)
    lines = ["# Disposition pass report", "", LABEL, "", f"gate: {gate_doc['result']} rubric {gate_doc['rubric']}"]
    lines += [f"demoted to cannot: {len(gate_doc['demoted'])}"]
    for persona, classes in gate_doc["stats"].items():
        for mark, s in classes.items():
            kinds = ", ".join(f"{k} {n}" for k, n in sorted(s["verified_by_kind"].items())) or "none"
            lines.append(
                f"- {persona} {mark}: marks {s['marks']} verified {s['verified']} ({kinds}) "
                f"unverified {s['unverified']} demoted {s['demoted']}"
            )
    rep = repeat_diagnostic(directory, root)
    lines += [
        "",
        "## Repeat diagnostic (report-only)",
        f"same-model repeat: {rep['agree']}/{rep['judged']} agree",
        DEVELOPMENT,
    ]
    lines += [f"- {m}: {a}/{n}" for m, (n, a) in rep["classes"].items()]
    for persona in PERSONAS:
        if not (directory / f"key-{persona}.json").exists():
            continue
        lines += ["", f"## {persona}", "headline (in-session block real = actions_miss on break and divergent_high):"]
        for kind, row in headline(directory, persona, root).items():
            lines.append(f"- {kind}: {sum(row.values())} items: " + ", ".join(f"{k} {v}" for k, v in sorted(row.items())))
        tally: dict[str, int] = {}
        undecided: list[str] = []
        unknown: dict[str, int] = {}
        for item, decision, box in decisions(directory, persona, root):
            if decision is None:
                continue
            if decision.reason:
                note = ""
                if (item["kind"], decision.reason) == UNCHECKED:
                    note = f" PR {item['change_id']} head {str(item['head_sha'])[:12]} kind {item['kind']}: {UNCHECKED_LABEL}"
                undecided.append(f"{item['index']} {decision.reason}{note}")
                continue
            card = _card(directory, persona, item["input"], str(decision.cause_claim))
            key = f"{decision.erring_lane} area={card.get('area')} impact={card.get('impact')}"
            tally[key] = tally.get(key, 0) + 1
            if box and box["claims"][str(decision.cause_claim)]["anchor"] == "unknown":
                label = f"{item['kind']} {decision.erring_lane}"
                unknown[label] = unknown.get(label, 0) + 1
        lines += [f"- {k}: {v}" for k, v in sorted(tally.items())]
        lines += [f"decided items resting on an unknown anchor: {sum(unknown.values())}"]
        lines += [f"- {k}: {v}" for k, v in sorted(unknown.items())]
        lines += ["undecided:"] + [f"- {u}" for u in undecided]
    lines += [
        "",
        "## Blindness residuals",
        "- cards never read gate_rounds or finding-naming context rows of the plan",
        "- critique-id citations inside quoted plan text are elided as [finding-ref]",
        "- unknown anchors are unevenly distributed between the lanes (in-session anchors fail the SAFE rule more often)",
        "- bound: plan_critic a quarter of its read-back items (floor, excludes included)",
        "- bound: code_reviewer 3 items, at most 1 other than an unchecked actions_only_high cannot_determine item",
        "- a code_reviewer bound breach stops the whole PR",
    ]
    text = "\n".join(lines) + "\n"
    (directory / "REPORT.md").write_text(text, encoding="utf-8")
    return text
