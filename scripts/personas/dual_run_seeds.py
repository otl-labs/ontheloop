"""Read-only scorer for a planted-defect bank of the code_reviewer dual-run (rec-5751; Decision 221 cl.2 and cl.4).

CLI: python -m scripts.personas.dual_run_seeds {digest|anchors|score} ... Prints one JSON object (score) or a value; exit 0, or
1 with a typed `error: <class word>` line on stderr. No network, no warehouse read, no write.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

from scripts.persona_contracts import findings_read
from scripts.persona_contracts.findings import FindingRow
from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import pairing, registration
from scripts.personas.dual_run.__main__ import ROOT
from scripts.personas.dual_run.judge import Finding, HeadFacts, Review, in_set, matches
from scripts.personas.dual_run.registration import REF, Git, Row

REGISTERED: dict[str, str] = {
    "code_reviewer": "f163250ea93d851114892565c4267feb4b769b7a6f3f8d58d6fdd0eb3fe8e3c9",  # pragma: allowlist secret
}
LANES = ("in_session", "actions")
_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


class ScoreError(RuntimeError):
    """A typed refusal; the message is one fixed class word."""


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _yaml(path: Path, word: str) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        raise ScoreError(word) from None


def load_key(path: Path) -> dict[str, Any]:
    doc = _yaml(path, "key_malformed")
    if not isinstance(doc, dict) or not isinstance(doc.get("seeds"), list):
        raise ScoreError("key_malformed")
    return doc


def hunk_lines(text: str) -> Counter[tuple[str, str]]:
    """Added and removed lines inside hunks only, as a multiset: ignores headers, context and line numbers."""
    out: Counter[tuple[str, str]] = Counter()
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        found = _HUNK.match(lines[i])
        i += 1
        if not found:
            continue
        old = int(found.group(1) if found.group(1) is not None else 1)
        new = int(found.group(2) if found.group(2) is not None else 1)
        while (old > 0 or new > 0) and i < len(lines):
            line = lines[i]
            i += 1
            if line.startswith("+"):
                out[("+", line[1:])] += 1
                new -= 1
            elif line.startswith("-"):
                out[("-", line[1:])] += 1
                old -= 1
            elif line.startswith("\\"):
                continue
            else:
                old -= 1
                new -= 1
    return out


def anchor_lines(git: Git, rev: str, file: str, text: str) -> list[int] | None:
    body = git("show", f"{rev}:{file}")
    if body is None:
        return None
    want = text.strip()
    return [n for n, line in enumerate(body.splitlines(), start=1) if line.strip() == want]


def _anchors(defect: dict[str, Any]) -> list[tuple[str, str]]:
    base = [(str(defect["file"]), str(defect["anchor_text"]))]
    return base + [(str(a["file"]), str(a["anchor_text"])) for a in defect.get("alternates") or []]


def resolve_defect(git: Git, rev: str, defect: dict[str, Any]) -> tuple[list[tuple[str, int]], str | None]:
    """(anchor lines as (file, line), a reason: anchor_unresolved or anchor_ambiguous) of one defect at rev."""
    lines: list[tuple[str, int]] = []
    reason = None
    for file, text in _anchors(defect):
        found = anchor_lines(git, rev, file, text)
        if not found:
            reason = reason or "anchor_unresolved"
        elif len(found) > 1:
            reason = "anchor_ambiguous" if reason != "anchor_unresolved" else reason
        lines += [(file, n) for n in found or []]
    return lines, reason


def unresolved_defects(git: Git, key: dict[str, Any], seed_id: str, rev: str) -> list[str]:
    seed = next((s for s in key["seeds"] if s.get("seed_id") == seed_id), None)
    if seed is None:
        raise ScoreError("seed_unknown")
    out = []
    for defect in seed.get("defects") or []:
        _lines, reason = resolve_defect(git, rev, defect)
        if reason:
            out.append(f"{defect['defect_id']}:{reason}")
    return out


def _grade(findings: tuple[Finding, ...], anchors: list[tuple[str, int]], row: Row) -> str:
    graded = False
    for finding in findings:
        if not any(matches(finding, Finding(f, n, None), row) for f, n in anchors):
            continue
        if in_set(finding, row.blocking_severities):
            return "hit"
        graded = graded or in_set(finding, row.nit_severities)
    return "found_under_graded" if graded else "miss"


def _diff_lines(git: Git, head: str) -> Counter[tuple[str, str]] | None:
    out = git("diff", "--no-renames", "--unified=0", f"{head}^", head)
    return None if out is None else hunk_lines(out)


def _in_session(facts: HeadFacts) -> tuple[Review | None, str | None]:
    review, why = pairing.in_session_side(facts)
    return review, {"unstable": "in_session_unstable", "no_pair": "in_session_failure"}.get(why or "", why)


class Scorer:
    def __init__(self, key: dict[str, Any], rows: list[FindingRow], gaps: set[str], row: Row, git: Git, persona: str) -> None:
        self.key, self.row, self.git, self.persona, self.gaps = key, row, git, persona, gaps
        agent = findings_read._registry_keys()[persona]
        self.reviews = {lane: tool.reviews_by_head([r for r in rows if r.agent_type == agent], agent, lane) for lane in LANES}

    def evaluate(self, seed: dict[str, Any], head: str, patch_lines: Counter[tuple[str, str]]) -> dict[str, Any]:
        """{reasons: head-level reasons, defects: scored defects, anchor: [(defect_id, reason)]} for one head."""
        sid = str(seed["seed_id"])
        if self.git("cat-file", "-e", head) is None:
            return {"reasons": ["head_absent"], "defects": [], "anchor": []}
        reasons: list[str] = []
        if _diff_lines(self.git, head) != patch_lines:
            reasons.append("head_patch_mismatch")
        facts = HeadFacts(
            head, 0.0, in_session=self.reviews["in_session"].get(head, []), actions=self.reviews["actions"].get(head, [])
        )
        ref, why = _in_session(facts)
        cand = pairing.actions_review(facts)
        reasons += [why] if why else []
        reasons += [] if cand else ["actions_missing"]
        reasons += ["actions_gap"] if head in self.gaps else []
        scored: list[dict[str, Any]] = []
        anchor: list[tuple[str, str]] = []
        for defect in seed.get("defects") or []:
            lines, bad = resolve_defect(self.git, head, defect)
            if bad:
                anchor.append((str(defect["defect_id"]), bad))
            elif not reasons and ref is not None and cand is not None:
                scored.append(
                    {
                        "seed_id": sid,
                        "defect_id": defect["defect_id"],
                        "origin": defect.get("origin"),
                        "dimension": defect.get("dimension"),
                        "reach": defect.get("reach"),
                        "in_session": _grade(ref.findings, lines, self.row),
                        "actions": _grade(cand.findings, lines, self.row),
                    }
                )
        return {"reasons": reasons, "defects": _mask(scored), "anchor": anchor}


def _run_rows(sheet: Path, key: dict[str, Any]) -> list[dict[str, Any]]:
    doc = _yaml(sheet, "run_sheet_malformed")
    runs = doc.get("runs") if isinstance(doc, dict) else None
    if not isinstance(runs, list) or not all(
        isinstance(r, dict) and isinstance(r.get("seed_id"), str) and isinstance(r.get("head_sha"), str) and "pr" in r
        for r in runs
    ):
        raise ScoreError("run_sheet_malformed")
    known = {s.get("seed_id") for s in key["seeds"]}
    if any(r["seed_id"] not in known for r in runs):
        raise ScoreError("run_sheet_unknown_seed")
    return runs


def _patches(key: dict[str, Any], directory: Path) -> dict[str, Counter[tuple[str, str]]]:
    out: dict[str, Counter[tuple[str, str]]] = {}
    for seed in key["seeds"]:
        sid = str(seed["seed_id"])
        path = directory / Path(str(seed.get("patch") or f"{sid}.patch")).name
        if not path.is_file():
            raise ScoreError("patch_missing")
        if file_sha256(path) != seed.get("patch_sha256"):
            raise ScoreError("patch_digest_mismatch")
        out[sid] = hunk_lines(path.read_text(encoding="utf-8", errors="replace"))
    return out


def _read_findings(path: Path, runs: list[dict[str, Any]], persona: str) -> tuple[list[FindingRow], set[str]]:
    heads = {str(r["head_sha"]) for r in runs}
    rows: list[FindingRow] = []
    gaps: set[str] = set()
    names = set(FindingRow.__dataclass_fields__)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        raise ScoreError("findings_malformed") from None
    for line in lines:
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            raise ScoreError("findings_malformed") from None
        if not isinstance(doc, dict):
            raise ScoreError("findings_malformed")
        if "gap" in doc:
            gap = doc["gap"] if isinstance(doc["gap"], dict) else {}
            if gap.get("head_sha") in heads and gap.get("route") in (persona, "", None):
                gaps.add(str(gap["head_sha"]))
            continue
        try:
            rows.append(FindingRow(**{k: v for k, v in doc.items() if k in names}))
        except TypeError:
            raise ScoreError("findings_malformed") from None
    return rows, gaps


def _mask(defects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add masked: the lanes whose non-hit on a defect sits beside a hit of the same lane on another plant of the head."""
    hits = {lane: sum(d[lane] == "hit" for d in defects) for lane in LANES}
    return [{**d, "masked": [lane for lane in LANES if d[lane] != "hit" and hits[lane] > 0]} for d in defects]


def _breaks(defects: list[dict[str, Any]], head: str) -> list[dict[str, Any]]:
    return [
        {**d, "head": head}
        for d in defects
        if d["in_session"] == "hit" and d["actions"] != "hit" and "actions" not in d["masked"]
    ]


def _indeterminate(defects: list[dict[str, Any]], head: str) -> list[dict[str, Any]]:
    return [{**d, "head": head} for d in defects if d["actions"] != "hit" and d["masked"]]


def _share(defects: list[dict[str, Any]], lane: str) -> float | None:
    return sum(d[lane] == "hit" for d in defects) / len(defects) if defects else None


def score(
    persona: str, key_path: Path, patches: Path, sheet: Path, findings: Path, git: Git, scorer_path: Path
) -> dict[str, Any]:
    """Score a run sheet against the registered key; returns replaced, replaced_complete, not_run, seeded_breaks, recall.

    Inputs: persona name, key file, patch dir, run-sheet file, findings JSONL, a git callable, the scorer's own path.
    Raises ScoreError with a typed refusal code when an input is unregistered, missing or malformed.
    """
    if persona not in REGISTERED:
        raise ScoreError("persona_unregistered")
    try:
        digest = file_sha256(key_path)
    except OSError:
        raise ScoreError("key_digest_mismatch") from None
    if digest != REGISTERED[persona]:
        raise ScoreError("key_digest_mismatch")
    key = load_key(key_path)
    patch_lines = _patches(key, patches)
    runs = _run_rows(sheet, key)
    rows, gaps = _read_findings(findings, runs, persona)
    text = registration.show(git, REF, registration.PATH)
    if text is None:
        raise ScoreError("registration_absent")
    try:
        row = registration.parse_row(text, persona)
    except registration.RegistrationError:
        raise ScoreError("registration_invalid") from None
    scorer = Scorer(key, rows, gaps, row, git, persona)
    seeds = {str(s["seed_id"]): s for s in key["seeds"]}
    last = {str(r["seed_id"]): r for r in runs}
    out: dict[str, Any] = {"persona": persona, "digest_ok": True}
    out["scorer_blob"] = (git("hash-object", str(scorer_path)) or "").strip()
    out["registration_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    out["judge_tree"] = registration.tree_hash(git, REF, "scripts/personas/dual_run")
    heads, replaced, replaced_complete, incomplete, defects, breaks, indeterminate = [], [], [], [], [], [], []
    for r in runs:
        sid, head = str(r["seed_id"]), str(r["head_sha"])
        result = scorer.evaluate(seeds[sid], head, patch_lines[sid])
        is_last = last[sid] is r
        if is_last:
            heads.append({"seed_id": sid, "head": head})
            for why in result["reasons"]:
                incomplete.append({"seed_id": sid, "head": head, "reason": why})
            for defect_id, why in result["anchor"]:
                incomplete.append({"seed_id": sid, "head": head, "reason": why, "defect_id": defect_id})
            defects += result["defects"]
            breaks += _breaks(result["defects"], head)
            indeterminate += _indeterminate(result["defects"], head)
        elif result["reasons"] or result["anchor"]:
            replaced.append({"seed_id": sid, "head": head, "reasons": result["reasons"] + [w for _d, w in result["anchor"]]})
        else:
            replaced_complete.append({"seed_id": sid, "head": head, "defects": result["defects"]})
            breaks += _breaks(result["defects"], head)
            indeterminate += _indeterminate(result["defects"], head)
    out.update(heads=heads, replaced=replaced, replaced_complete=replaced_complete, incomplete=incomplete)
    out["not_run"] = sorted(set(seeds) - set(last))
    out["defects"] = defects
    out["seeded_breaks"] = breaks
    out["indeterminate"] = indeterminate
    reach_out = [d for d in defects if d["reach"] == "out"]
    out["recall"] = {lane: {"overall": _share(defects, lane), "out": _share(reach_out, lane)} for lane in LANES}
    return out


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dual_run_seeds", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="verb", required=True)
    digest = sub.add_parser("digest")
    digest.add_argument("--key", required=True)
    anchors = sub.add_parser("anchors")
    anchors.add_argument("--key", required=True)
    anchors.add_argument("--seed-id", required=True)
    anchors.add_argument("--rev", default="HEAD")
    sc = sub.add_parser("score")
    for name in ("persona", "key", "patches", "run-sheet", "findings"):
        sc.add_argument(f"--{name}", required=True)
    return parser


def main(argv: list[str] | None = None, git: Git | None = None) -> int:
    args = _parser().parse_args(argv)
    git = git or registration.make_git(ROOT)
    try:
        if args.verb == "digest":
            try:
                print(file_sha256(Path(args.key)))
            except OSError:
                raise ScoreError("key_malformed") from None
        elif args.verb == "anchors":
            bad = unresolved_defects(git, load_key(Path(args.key)), args.seed_id, args.rev)
            for line in bad:
                print(line)
            return 1 if bad else 0
        else:
            result = score(
                args.persona,
                Path(args.key),
                Path(args.patches),
                Path(args.run_sheet),
                Path(args.findings),
                git,
                Path(__file__),
            )
            print(json.dumps(result, sort_keys=True))
    except ScoreError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
