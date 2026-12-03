"""Un-blinding and record logic of the disposition pass: erring_lane and cause_class derived by a table (rec-5994)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from scripts.personas.disposition.packets import step1_reason
from scripts.personas.dual_run import records, registration

MARKS = ("holds_blocking", "holds_nit", "not", "either", "cannot")
THRESHOLD = 0.80
MIN_OPERATOR = 10
PERSONAS = ("plan_critic", "code_reviewer")
J = "J"
_AM, _AF, _IM, _IF, _BD, _SM = (
    "actions_miss",
    "actions_false_alarm",
    "in_session_miss",
    "in_session_false_alarm",
    "both_defensible",
    "subject_mismatch",
)
_SG, _WA = "severity_grading", "wrong_anchor"
_MISMATCH = ((_SM, _WA),) * 4
_NONE_AOH = ((_IM, J), (_AF, _SG), (_AF, J), (_BD, J))
_NIT_AOH = ((_IM, _SG), (_AF, _SG), (_AF, J), (_BD, J))
_NONE_UG = ((_AM, _SG), (_IF, _SG), (_IF, J), (_BD, J))
_NONE_BRK = ((_AM, J), (_IF, _SG), (_IF, J), (_BD, J))
_NIT_BRK = ((_AM, _SG), (_IF, _SG), (_IF, J), (_BD, J))
_GRID: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("actions_only_high", "none"): _NONE_AOH,
    ("actions_only_high", "in_session_blocking"): _MISMATCH,
    ("actions_only_high", "in_session_nit"): _NIT_AOH,
    ("under_graded", "none"): _NONE_UG,
    **{(kind, "none"): _NONE_BRK for kind in ("break", "divergent_high")},
    **{(kind, "actions_blocking"): _MISMATCH for kind in ("break", "divergent_high")},
    **{(kind, "actions_nit"): _NIT_BRK for kind in ("break", "divergent_high")},
}
CELLS: dict[tuple[str, str, str], tuple[str, str]] = {
    (kind, grouping, mark): (cell if mark != "cannot" else ("cannot_determine", ""))
    for (kind, grouping), cells in _GRID.items()
    for mark, cell in zip(MARKS, (*cells, ("cannot_determine", "")), strict=True)
}
_GROUP_LANE = {"actions_only_high": "in_session", "break": "actions", "divergent_high": "actions"}


@dataclass(frozen=True)
class Decision:
    erring_lane: str | None = None
    cause_class: str | None = None
    cause_claim: str | None = None
    reason: str | None = None


def severity_class(severity: str | None, row: Any) -> str | None:
    """blocking, nit or None for a claim severity read against the row's severity sets."""
    for name, entries in (("blocking", row.blocking_severities), ("nit", row.nit_severities)):
        for entry in entries:
            if severity == (entry.get("severity") if isinstance(entry, dict) else entry):
                return name
    return None


def mark_of(judged: dict[str, Any], operator: str | None, row: Any) -> str:
    """One of the five marks: the operator's mark replaces the judge's (matters, not); technical and cannot keep it."""
    if operator == "M":
        return "holds_blocking"
    if operator == "N":
        return "not"
    holds = judged.get("holds")
    if holds == "holds":
        return {"blocking": "holds_blocking", "nit": "holds_nit"}.get(
            severity_class(judged.get("severity"), row) or "", "cannot"
        )
    return holds if holds in ("not", "either") else "cannot"


def _grouping(kind: str, cid: str, claims: dict[str, Any], groups: list[list[str]], row: Any) -> str:
    lane = _GROUP_LANE.get(kind)
    if lane is None:
        return "none"
    mates = {m for g in groups if cid in g for m in g if m != cid and claims.get(m, {}).get("lane") == lane}
    classes = {severity_class(claims[m]["severity"], row) for m in mates}
    return f"{lane}_blocking" if "blocking" in classes else f"{lane}_nit" if "nit" in classes else "none"


def _number(cid: str) -> int:
    return int(cid[1:])


def decide(
    item: dict[str, Any],
    claims: dict[str, Any],
    judged: dict[str, Any],
    operator: dict[str, str],
    groups: list[list[str]],
    row: Any,
) -> Decision:
    """erring_lane and cause_class of one item, or an undecided reason; the seven steps run in the contract's fixed order."""
    reason = step1_reason(item["kind"], item["subject"], bool(item.get("collision")), item.get("status"))
    if reason:
        return Decision(reason=reason)
    vocab = records.vocabularies(row.disposition)
    ids = sorted(item["decisive"], key=_number)
    marks = {c: mark_of(judged.get(c, {}), operator.get(c), row) for c in ids}
    if not ids or "cannot" in marks.values():
        return Decision(reason="cannot_determine")
    cells: list[tuple[str, str, str, bool]] = []
    for cid in ids:
        lane, cause = CELLS[(item["kind"], _grouping(item["kind"], cid, claims, groups, row), marks[cid])]
        from_j = cause == J
        if from_j:
            cause = str(judged.get(cid, {}).get("cause") or "")
            if cause not in vocab["cause_class"]:
                return Decision(reason="cannot_determine")
        cells.append((lane, cause, cid, from_j))
    if item["kind"] in ("break", "divergent_high"):
        pick = _aggregate(cells)
    else:
        pick = cells[0]
    lane, cause, cid, from_j = pick
    if lane == _AM and from_j and judged.get(cid, {}).get("needs_outside_repo"):
        cause = "input_asymmetry" if "input_asymmetry" in vocab["cause_class"] else "out_of_reach"
    return Decision(lane, cause, cid)


def _aggregate(cells: list[tuple[str, str, str, bool]]) -> tuple[str, str, str, bool]:
    if all(c[0] == _SM for c in cells):
        return cells[0]
    for wanted in (_AM, _BD, _IF):
        for cell in cells:
            if cell[0] == wanted:
                return cell
    return cells[0]


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _row(root: Path, persona: str) -> Any:
    return registration.parse_row((root / registration.PATH).read_text(encoding="utf-8"), persona)


def _operator(directory: Path) -> dict[str, str]:
    path = directory / "marks.json"
    return _json(path) if path.exists() else {}


def _class(mark: str) -> str | None:
    return "blocking" if mark == "holds_blocking" else "clear" if mark in ("not", "holds_nit") else None


def _judgement(directory: Path, name: str, input_id: str) -> dict[str, Any] | None:
    path = directory / name / f"{input_id}.json"
    return _json(path) if path.exists() else None


def gate(directory: Path, root: Path) -> dict[str, Any]:
    """The gate over the operator sample: his blind marks when 10 or more are matters or not, else judge vs repeat."""
    sample = _json(directory / "sample.json")
    marks = _operator(directory)
    rows: list[dict[str, Any]] = []
    for entry in sample:
        persona, input_id, cid = entry["persona"], entry["input"], entry["claim_id"]
        row = _row(root, persona)
        first = ((_judgement(directory, "judgements", input_id) or {}).get("claims") or {}).get(cid, {})
        again = ((_judgement(directory, "judgements-repeat", input_id) or {}).get("claims") or {}).get(cid)
        op = marks.get(f"{persona}/{input_id}/{cid}")
        rows.append(
            {
                "persona": persona,
                "judge": _class(mark_of(first, None, row)),
                "repeat": _class(mark_of(again, None, row)) if again is not None else None,
                "judge_mark": mark_of(first, None, row),
                "repeat_mark": mark_of(again, None, row) if again is not None else None,
                "op": {"M": "blocking", "N": "clear"}.get(op or ""),
            }
        )
    marked = [r for r in rows if r["op"]]
    operator = len(marked) >= MIN_OPERATOR
    basis = marked if operator else [r for r in rows if r["repeat_mark"] is not None]
    other = "op" if operator else "repeat"

    def figures(part: list[dict[str, Any]]) -> dict[str, Any]:
        agree = sum(r["judge"] is not None and r["judge"] == r[other] for r in part)
        return {"judged": len(part), "agree": agree, "agreement": round(agree / len(part), 3) if part else 0.0}

    both = [r for r in rows if r["repeat_mark"] is not None]
    severity = round(sum(r["judge_mark"] == r["repeat_mark"] for r in both) / len(both), 3) if both else None
    total = figures(basis)
    out = {
        "source": "operator" if operator else "llm_repeat",
        **total,
        "threshold": THRESHOLD,
        "result": "PASS" if total["judged"] and total["agreement"] >= THRESHOLD else "FAIL",
        "severity_agreement": severity,
        "per_persona": {p: figures([r for r in basis if r["persona"] == p]) for p in PERSONAS},
    }
    (directory / "gate.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def require_gate(directory: Path) -> None:
    path = directory / "gate.json"
    if not path.exists() or _json(path).get("result") != "PASS":
        raise ValueError("gate_not_passed")


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def shares_run(left: str, right: str, size: int = 6) -> bool:
    """True when the two texts share a run of size or more consecutive words."""
    a, b = _words(left), _words(right)
    grams = {tuple(a[i : i + size]) for i in range(len(a) - size + 1)}
    return any(tuple(b[i : i + size]) in grams for i in range(len(b) - size + 1))


def decisions(
    directory: Path, persona: str, root: Path
) -> list[tuple[dict[str, Any], Decision | None, dict[str, Any] | None]]:
    """(key item, its decision, its input's key box) for every key item; a decision is None for a non-judged status."""
    key = _json(directory / f"key-{persona}.json")
    row, operator = _row(root, persona), _operator(directory)
    out: list[tuple[dict[str, Any], Decision | None, dict[str, Any] | None]] = []
    for item in key["items"]:
        if item["status"] in ("excluded", "open", "already_recorded"):
            out.append((item, None, None))
            continue
        box = key["inputs"].get(item["input"]) if item["input"] else None
        doc = _judgement(directory, "judgements", item["input"]) if item["input"] else None
        if item["status"] == "judge" and (box is None or doc is None):
            raise ValueError("missing_judgement")
        ops = {c: v for k, v in operator.items() if k.startswith(f"{persona}/{item['input']}/") for c in [k.rsplit("/", 1)[1]]}
        claims = box["claims"] if box else {}
        out.append((item, decide(item, claims, (doc or {}).get("claims", {}), ops, (doc or {}).get("groups", []), row), box))
    return out


def write_records(directory: Path, persona: str, root: Path, today: date | None = None) -> list[str]:
    """One record per decided item under audits/dual-run/<persona>/; refuses without a PASS gate, never rewrites a file."""
    require_gate(directory)
    readback = _json(directory / f"readback-{persona}.json")
    sha = readback.get("registration_sha256")
    if not isinstance(sha, str):
        raise ValueError("readback_lacks_registration")
    vocab = records.vocabularies(_row(root, persona).disposition)
    heads = {(p["change_id"], h["head_sha"]): h for p in readback["prs"] for h in p["heads"]}
    folder, written, built = root / records.ROOT_DIR / persona, [], []
    for item, decision, box in decisions(directory, persona, root):
        if decision is None or decision.reason or box is None:
            continue
        claim = box["claims"][decision.cause_claim]
        mark = (_judgement(directory, "judgements", item["input"]) or {})["claims"][decision.cause_claim]
        sketch = str(mark.get("check_sketch") or "")[: records.SKETCH_MAX] if mark.get("deterministic_candidate") else ""
        if sketch and (shares_run(sketch, claim["raw_title"]) or shares_run(sketch, claim["title"])):
            raise ValueError("sketch_shares_title")
        head = heads.get((item["change_id"], item["head_sha"]), {})
        rec = records.Record(
            persona=persona,
            head_sha=item["head_sha"],
            change_id=item["change_id"],
            in_session_run_ref=head.get("in_session_run_ref"),
            actions_run_ref=head.get("actions_run_ref"),
            subject=item["subject"],
            kind=item["kind"],
            erring_lane=str(decision.erring_lane),
            cause_class=str(decision.cause_class),
            deterministic_candidate=bool(mark.get("deterministic_candidate")),
            check_sketch=sketch,
            disposed_on=today or date.today(),
            registration_sha256=sha,
        )
        if not records.in_vocabulary(rec, vocab):
            raise ValueError("record_not_in_vocabulary")
        built.append((folder / records.record_name(rec.head_sha, rec.subject), rec))
    if any(path.exists() for path, _ in built):
        raise ValueError("record_exists")
    folder.mkdir(parents=True, exist_ok=True)
    for path, rec in built:
        path.write_text(yaml.safe_dump(rec.model_dump(mode="json"), sort_keys=True), encoding="utf-8")
        written.append(path.name)
    return written


def coverage(directory: Path, persona: str, readback: Path, root: Path, new_files: int) -> dict[str, Any]:
    """Each read-back item as recorded, undecided (with its reason), excluded, open or already_recorded, else unaccounted."""
    listed = _json(readback)["undisposed"]
    by_id = {
        (i["change_id"], i["head_sha"], i["subject"], i["kind"]): (i, d) for i, d, _ in decisions(directory, persona, root)
    }
    counts: dict[str, int] = {}
    for entry in listed:
        item, decision = by_id.get((entry["change_id"], entry["head_sha"], entry["subject"], entry["kind"]), (None, None))
        if item is None:
            label = "unaccounted"
        elif item["status"] in ("excluded", "open", "already_recorded"):
            label = item["status"]
        elif decision is not None and decision.reason:
            label = f"undecided {decision.reason}"
        elif (root / records.ROOT_DIR / persona / item["name"]).exists():
            label = "recorded"
        else:
            label = "unaccounted"
        counts[label] = counts.get(label, 0) + 1
    return {"counts": counts, "new_files": new_files, "unaccounted": counts.get("unaccounted", 0)}


def _fable_agreement(directory: Path, root: Path) -> float | None:
    sample = _json(directory / "sample.json") if (directory / "sample.json").exists() else []
    same = total = 0
    for e in sample:
        other = (_judgement(directory, "judgements-fable", e["input"]) or {}).get("claims", {}).get(e["claim_id"])
        mine = (_judgement(directory, "judgements", e["input"]) or {}).get("claims", {}).get(e["claim_id"], {})
        if other is not None:
            row = _row(root, e["persona"])
            total += 1
            same += _class(mark_of(mine, None, row)) == _class(mark_of(other, None, row))
    return round(same / total, 3) if total else None


def report(directory: Path, root: Path) -> str:
    """REPORT.md: gate source and figures, erring_lane by area and impact per persona, undecided items, residuals."""
    gate_doc = _json(directory / "gate.json")
    lines = [
        "# Disposition pass report",
        "",
        f"gate: {gate_doc['source']} {gate_doc['result']} {gate_doc['agree']}/{gate_doc['judged']}",
    ]
    lines += [
        f"severity agreement judge vs repeat: {gate_doc.get('severity_agreement')}",
        f"fable agreement: {_fable_agreement(directory, root)}",
    ]
    marked = {k.rsplit("/", 1)[0] for k in _operator(directory)}
    for persona in PERSONAS:
        if not (directory / f"key-{persona}.json").exists():
            continue
        tally: dict[str, int] = {}
        undecided: list[str] = []
        llm_only = 0
        for item, decision, _box in decisions(directory, persona, root):
            if decision is None:
                continue
            if decision.reason:
                undecided.append(f"{item['index']} {decision.reason}")
                continue
            card = _card(directory, persona, item["input"], str(decision.cause_claim))
            tally_key = f"{decision.erring_lane} area={card.get('area')} impact={card.get('impact')}"
            tally[tally_key] = tally.get(tally_key, 0) + 1
            llm_only += not any(f"{persona}/{item['input']}" == m for m in marked)
        lines += ["", f"## {persona}", f"decided by the LLM judge alone: {llm_only}"]
        lines += [f"- {k}: {v}" for k, v in sorted(tally.items())]
        lines += ["undecided:"] + [f"- {u}" for u in undecided]
    lines += [
        "",
        "## Blindness residuals",
        "- cards never read gate_rounds or finding-naming context rows of the plan",
        "- critique-id citations inside quoted plan text are elided as [finding-ref]",
    ]
    text = "\n".join(lines) + "\n"
    (directory / "REPORT.md").write_text(text, encoding="utf-8")
    return text


def _card(directory: Path, persona: str, input_id: str, claim_id: str) -> dict[str, Any]:
    path = directory / "cards" / persona / f"{input_id}.json"
    if not path.exists():
        return {}
    return next((c for c in _json(path)["cards"] if c["claim_id"] == claim_id), {})
