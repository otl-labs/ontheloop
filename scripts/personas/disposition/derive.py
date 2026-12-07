"""Un-blinding and record logic of the disposition pass: erring_lane and cause_class derived by a table (rec-5994)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from scripts.personas.disposition.gate import MARKS, mark_of, read_json, require_gate, row_of, severity_class
from scripts.personas.disposition.packets import step1_reason
from scripts.personas.dual_run import records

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
    groups: list[list[str]],
    row: Any,
) -> Decision:
    """erring_lane and cause_class of one item, or an undecided reason; the seven steps run in the contract's fixed order."""
    reason = step1_reason(item["kind"], item["subject"], bool(item.get("collision")), item.get("status"))
    if reason:
        return Decision(reason=reason)
    vocab = records.vocabularies(row.disposition)
    ids = sorted(item["decisive"], key=_number)
    marks = {c: mark_of(judged.get(c, {}), row) for c in ids}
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


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def shares_run(left: str, right: str, size: int = 6) -> bool:
    """True when the two texts share a run of size or more consecutive words."""
    a, b = _words(left), _words(right)
    grams = {tuple(a[i : i + size]) for i in range(len(a) - size + 1)}
    return any(tuple(b[i : i + size]) in grams for i in range(len(b) - size + 1))


def judgement(directory: Path, persona: str, input_id: str, name: str = "judgements") -> dict[str, Any] | None:
    path = directory / name / persona / f"{input_id}.json"
    return read_json(path) if path.exists() else None


def _demoted(directory: Path) -> set[str]:
    path = directory / "gate.json"
    return set(read_json(path).get("demoted") or []) if path.exists() else set()


def decisions(
    directory: Path, persona: str, root: Path
) -> list[tuple[dict[str, Any], Decision | None, dict[str, Any] | None]]:
    """(key item, its decision, its input's key box) for every key item; a decision is None for a non-judged status."""
    key = read_json(directory / f"key-{persona}.json")
    row, demoted = row_of(root, persona), _demoted(directory)
    out: list[tuple[dict[str, Any], Decision | None, dict[str, Any] | None]] = []
    for item in key["items"]:
        if item["status"] in ("excluded", "open", "already_recorded"):
            out.append((item, None, None))
            continue
        box = key["inputs"].get(item["input"]) if item["input"] else None
        doc = judgement(directory, persona, item["input"]) if item["input"] else None
        if item["status"] == "judge" and (box is None or doc is None):
            raise ValueError("missing_judgement")
        marks = {
            c: ({**m, "holds": "cannot"} if f"{persona}/{item['input']}/{c}" in demoted else m)
            for c, m in (doc or {}).get("claims", {}).items()
        }
        claims = box["claims"] if box else {}
        out.append((item, decide(item, claims, marks, (doc or {}).get("groups", []), row), box))
    return out


def write_records(directory: Path, persona: str, root: Path, today: date | None = None) -> list[str]:
    """One record per decided item under audits/dual-run/<persona>/; refuses without a fresh PASS gate, never rewrites."""
    require_gate(directory)
    readback = read_json(directory / f"readback-{persona}.json")
    sha = readback.get("registration_sha256")
    if not isinstance(sha, str):
        raise ValueError("readback_lacks_registration")
    vocab = records.vocabularies(row_of(root, persona).disposition)
    heads = {(p["change_id"], h["head_sha"]): h for p in readback["prs"] for h in p["heads"]}
    folder, written, built = root / records.ROOT_DIR / persona, [], []
    for item, decision, box in decisions(directory, persona, root):
        if decision is None or decision.reason or box is None:
            continue
        claim = box["claims"][decision.cause_claim]
        mark = (judgement(directory, persona, item["input"]) or {})["claims"][decision.cause_claim]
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
        if not field_shapes_ok(rec):
            raise ValueError("record_field_shape")
        built.append((folder / records.record_name(rec.head_sha, rec.subject), rec))
    if any(path.exists() for path, _ in built):
        raise ValueError("record_exists")
    folder.mkdir(parents=True, exist_ok=True)
    for path, rec in built:
        path.write_text(dump_record(rec), encoding="utf-8")
        written.append(path.name)
    return written


HASH_KEYS = ("head_sha", "in_session_run_ref", "registration_sha256")
PRAGMA = "  # pragma: allowlist secret"
FIELD_SHAPES = {
    "head_sha": (re.compile(r"[0-9a-f]{40}"), False),
    "registration_sha256": (re.compile(r"[0-9a-f]{64}"), False),
    "in_session_run_ref": (re.compile(r"toolu_[A-Za-z0-9]{24}"), True),
    "actions_run_ref": (re.compile(r"litellm:gha:[0-9]+/[0-9]+/run/[0-9]+/run"), True),
}


def field_shapes_ok(rec: Any) -> bool:
    """True when the four hash and run-ref fields match their closed grammar (null allowed on the two run refs)."""
    for name, (pattern, nullable) in FIELD_SHAPES.items():
        value = getattr(rec, name)
        if value is None and nullable:
            continue
        if not isinstance(value, str) or not pattern.fullmatch(value):
            return False
    return True


def dump_record(rec: Any) -> str:
    """The record as sorted YAML; only the hash and run-ref lines carry the detect-secrets pragma."""
    lines = yaml.safe_dump(rec.model_dump(mode="json"), sort_keys=True).splitlines()
    return "\n".join(f"{ln}{PRAGMA}" if ln.split(":", 1)[0] in HASH_KEYS else ln for ln in lines) + "\n"


UNDECIDED_BOUND = ("unjudgeable_claim", "no_decisive_claim", "unhandled_kind", "cannot_determine")
BOUND_SHARE = 4
CODE_REVIEWER_LIMIT = 3
CODE_REVIEWER_OTHER_LIMIT = 1
UNCHECKED = ("actions_only_high", "cannot_determine")


class NoLimit(ValueError):
    """A persona with no item_outcomes bound entry; there is no default."""


def bound_of(persona: str, items: int) -> int:
    """The combined bound of a persona: plan_critic a quarter of its items (floor), code_reviewer 3 (operator 2026-12-06)."""
    if persona == "plan_critic":
        return items // BOUND_SHARE
    if persona == "code_reviewer":
        return CODE_REVIEWER_LIMIT
    raise NoLimit("no_limit_entry")


def coverage(
    directory: Path, persona: str, readback: Path, root: Path, new_files: int, planned: bool = False
) -> dict[str, Any]:
    """Each read-back item as recorded (would-record when planned), undecided with its reason, excluded or open.

    The bound is the persona's own (bound_of): the combined unjudgeable_claim, no_decisive_claim, unhandled_kind,
    cannot_determine and open count may not exceed it, and for code_reviewer at most one of them may be other than an
    actions_only_high cannot_determine item; unaccounted and outcome_mismatch must be 0. breach lists what failed.
    """
    if persona not in ("plan_critic", "code_reviewer"):
        raise NoLimit("no_limit_entry")
    if planned:
        require_gate(directory)
    listed = read_json(readback)["undisposed"]
    by_id = {
        (i["change_id"], i["head_sha"], i["subject"], i["kind"]): (i, d) for i, d, _ in decisions(directory, persona, root)
    }
    counts: dict[str, int] = {}
    other = 0
    for entry in listed:
        item, decision = by_id.get((entry["change_id"], entry["head_sha"], entry["subject"], entry["kind"]), (None, None))
        if item is None:
            label = "unaccounted"
        elif item["status"] in ("excluded", "open", "already_recorded"):
            label = item["status"]
            other += item["status"] == "open"
        elif decision is not None and decision.reason:
            label = f"undecided {decision.reason}"
            if decision.reason in UNDECIDED_BOUND and (item["kind"], decision.reason) != UNCHECKED:
                other += 1
        elif planned:
            label = "would-record"
        elif (root / records.ROOT_DIR / persona / item["name"]).exists():
            label = "recorded"
        else:
            label = "unaccounted"
        counts[label] = counts.get(label, 0) + 1
    limit = bound_of(persona, len(listed))
    soft = counts.get("open", 0) + sum(counts.get(f"undecided {r}", 0) for r in UNDECIDED_BOUND)
    breach = [
        name
        for name, bad in (
            ("unaccounted", counts.get("unaccounted", 0) > 0),
            ("outcome_mismatch", counts.get("undecided outcome_mismatch", 0) > 0),
            ("bound", soft > limit or (persona == "code_reviewer" and other > CODE_REVIEWER_OTHER_LIMIT)),
        )
        if bad
    ]
    return {
        "counts": counts,
        "new_files": new_files,
        "unaccounted": counts.get("unaccounted", 0),
        "items": len(listed),
        "limit": limit,
        "bounded": soft,
        "other": other,
        "breach": breach,
    }
