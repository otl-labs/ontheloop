"""Read-only scorer for the isolated one-defect variants of a planted-defect bank (rec-6271; Decision 221 cl.4).

CLI: python -m scripts.personas.dual_run_seed_variants {digest|anchors|score} ... Prints one JSON object (score), a value or
cause lines; exit 0, or 1 with a typed `error: <class word>` line on stderr. No network, no warehouse read, no write.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.persona_contracts import findings_read
from scripts.personas import dual_run_seeds as seeds
from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import pairing, registration
from scripts.personas.dual_run.__main__ import ROOT
from scripts.personas.dual_run.judge import HeadFacts
from scripts.personas.dual_run.registration import REF, Git, Row

REGISTERED: dict[str, str] = {
    "code_reviewer": "abd13002c09bdfdb90925687c8c830773d8643707880a63cf4e7234c03c864de",  # pragma: allowlist secret
}
ATTEMPTS = 3
CLEAR_AT = 2
ScoreError = seeds.ScoreError


def load_variants(path: Path) -> dict[str, Any]:
    doc = seeds._yaml(path, "variants_malformed")
    if not isinstance(doc, dict) or not isinstance(doc.get("variants"), list):
        raise ScoreError("variants_malformed")
    if not all(isinstance(v, dict) and isinstance(v.get("variant_id"), str) for v in doc["variants"]):
        raise ScoreError("variants_malformed")
    return doc


def _anchor(variant: dict[str, Any]) -> dict[str, str] | None:
    raw = variant.get("anchor")
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("file"), str) or not isinstance(raw.get("anchor_text"), str):
        raise ScoreError("variants_malformed")
    return {"file": raw["file"], "anchor_text": raw["anchor_text"], "alternates": []}  # type: ignore[dict-item]


def _own(key: dict[str, Any], variant: dict[str, Any]) -> dict[str, Any]:
    """The variant's own defect: the key's, or, for a re-expressed variant, the key's with its own anchor alone."""
    found = _defect(key, variant)
    anchor = _anchor(variant)
    return {**found, **anchor} if anchor else found


def _not_in_patch(git: Git, rev: str, anchor: dict[str, Any], patch_lines: Counter[tuple[str, str]]) -> bool:
    text = anchor["anchor_text"].strip()
    added = any(sign == "+" and body.strip() == text for sign, body in patch_lines)
    here = seeds.anchor_lines(git, rev, anchor["file"], anchor["anchor_text"])
    before = seeds.anchor_lines(git, f"{rev}^", anchor["file"], anchor["anchor_text"])
    return not (added and here and not before)


def _defect(key: dict[str, Any], variant: dict[str, Any]) -> dict[str, Any]:
    seed = next((s for s in key["seeds"] if s.get("seed_id") == variant.get("seed_id")), None)
    found = next((d for d in (seed or {}).get("defects") or [] if d.get("defect_id") == variant.get("defect_id")), None)
    if seed is None or found is None:
        raise ScoreError("variant_defect_unknown")
    return found


def _variant_patch(variants: Path, variant: dict[str, Any]) -> tuple[Path, Counter[tuple[str, str]]]:
    path = variants.parent / "patches" / Path(str(variant.get("patch") or f"{variant['variant_id']}.patch")).name
    if not path.is_file():
        raise ScoreError("patch_missing")
    if seeds.file_sha256(path) != variant.get("patch_sha256"):
        raise ScoreError("patch_digest_mismatch")
    return path, seeds.hunk_lines(path.read_text(encoding="utf-8", errors="replace"))


def _parent_lines(key: dict[str, Any], variants: Path, variant: dict[str, Any]) -> Counter[tuple[str, str]]:
    seed = next(s for s in key["seeds"] if s.get("seed_id") == variant.get("seed_id"))
    path = variants.parent / "patches" / Path(str(seed.get("patch") or f"{seed['seed_id']}.patch")).name
    if not path.is_file():
        raise ScoreError("patch_missing")
    if seeds.file_sha256(path) != seed.get("patch_sha256"):
        raise ScoreError("patch_digest_mismatch")
    return seeds.hunk_lines(path.read_text(encoding="utf-8", errors="replace"))


def _pairs(entry: dict[str, Any]) -> list[tuple[str, str]]:
    lines = entry.get("lines") or []
    return [(str(p[0]), str(p[1])) for p in lines if isinstance(p, (list, tuple)) and len(p) == 2]


def anchor_causes(git: Git, key: dict[str, Any], variants: Path, variant: dict[str, Any], rev: str) -> list[str]:
    """Typed causes ("<defect_id>:<cause>") that the variant is not an isolated one-defect change at rev."""
    own = _own(key, variant)
    anchor = _anchor(variant)
    _path, variant_lines = _variant_patch(variants, variant)
    parent_lines = _parent_lines(key, variants, variant)
    causes: list[str] = []
    _lines, bad = seeds.resolve_defect(git, rev, own)
    if bad:
        causes.append(f"{own['defect_id']}:own_{bad}")
    if anchor and _not_in_patch(git, rev, anchor, variant_lines):
        causes.append(f"{own['defect_id']}:own_anchor_not_in_patch")
    seed = next(s for s in key["seeds"] if s.get("seed_id") == variant.get("seed_id"))
    reverts = {str(r.get("defect_id")): r for r in variant.get("reverts") or [] if isinstance(r, dict)}
    for sibling in seed.get("defects") or []:
        sid = str(sibling["defect_id"])
        if sid == own["defect_id"] and not anchor:
            continue
        entry = reverts.get(sid)
        if entry is None:
            causes.append(f"{sid}:sibling_unlisted")
            continue
        recorded = _pairs(entry)
        if not recorded:
            causes.append(f"{sid}:reverts_empty")
            continue
        if any(line not in parent_lines for line in recorded):
            causes.append(f"{sid}:sibling_line_not_in_parent")
        elif any(line in variant_lines for line in recorded):
            causes.append(f"{sid}:sibling_present")
        else:
            here, _why = seeds.resolve_defect(git, rev, sibling)
            before, _why = seeds.resolve_defect(git, f"{rev}^", sibling)
            if here and not before:
                causes.append(f"{sid}:sibling_present")
    return causes


def _registration_row(git: Git, persona: str) -> tuple[str, Row]:
    text = registration.show(git, REF, registration.PATH)
    if text is None:
        raise ScoreError("registration_absent")
    try:
        return text, registration.parse_row(text, persona)
    except registration.RegistrationError:
        raise ScoreError("registration_invalid") from None


def _run_rows(sheet: Path, variants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    doc = seeds._yaml(sheet, "run_sheet_malformed")
    runs = doc.get("runs") if isinstance(doc, dict) else None
    if not isinstance(runs, list) or not all(
        isinstance(r, dict) and isinstance(r.get("variant_id"), str) and isinstance(r.get("head_sha"), str) and "pr" in r
        for r in runs
    ):
        raise ScoreError("run_sheet_malformed")
    known = {v["variant_id"] for v in variants}
    if any(r["variant_id"] not in known for r in runs):
        raise ScoreError("run_sheet_unknown_variant")
    return runs


def _status(hits: int, reference: str | None, in_session: str | None) -> str:
    if hits >= CLEAR_AT:
        return "cleared"
    if reference == "hit":
        return "break"
    if in_session is None:
        return "reference_needed"
    return "break" if in_session == "hit" else "recall_miss"


class Variants:
    def __init__(self, rows: list[Any], gaps: set[str], row: Row, git: Git, persona: str) -> None:
        agent = findings_read._registry_keys()[persona]
        self.row, self.git, self.gaps = row, git, gaps
        mine = [r for r in rows if r.agent_type == agent]
        self.reviews = {lane: tool.reviews_by_head(mine, agent, lane) for lane in seeds.LANES}

    def evaluate(self, key: dict[str, Any], variants: Path, variant: dict[str, Any], head: str) -> dict[str, Any]:
        out: dict[str, Any] = {
            "variant_id": variant["variant_id"],
            "seed_id": variant.get("seed_id"),
            "defect_id": variant.get("defect_id"),
            "head": head,
            "reference": variant.get("reference"),
            "attempts": [],
            "hits": 0,
            "in_session": None,
            "re_expressed": _anchor(variant) is not None,
            "reasons": [],
        }
        own = _own(key, variant)
        anchor = _anchor(variant)
        _path, patch_lines = _variant_patch(variants, variant)
        reasons: list[str] = []
        if self.git("cat-file", "-e", head) is None:
            return {**out, "status": "incomplete", "reasons": ["head_absent"]}
        if seeds._diff_lines(self.git, head) != patch_lines:
            reasons.append("head_patch_mismatch")
        lines, bad = seeds.resolve_defect(self.git, head, own)
        if bad:
            reasons.append(f"own_{bad}")
        if anchor and _not_in_patch(self.git, head, anchor, patch_lines):
            reasons.append("own_anchor_not_in_patch")
        if head in self.gaps:
            reasons.append("actions_gap")
        usable = sorted((r for r in self.reviews["actions"].get(head, []) if r.usable), key=pairing._ref_key)[:ATTEMPTS]
        graded = [(r, seeds._grade(r.findings, lines, self.row) if not bad else "miss") for r in usable]
        out["attempts"] = [
            {
                "run_ref": r.run_ref,
                "definition_sha256": r.definition_sha256,
                "served_model": r.served_model,
                "grade": g,
            }
            for r, g in graded
        ]
        out["hits"] = sum(g == "hit" for _r, g in graded)
        if len(usable) < ATTEMPTS:
            reasons.append("attempts_short")
        elif len({(r.definition_sha256, r.served_model) for r in usable}) > 1:
            reasons.append("mixed_configuration")
        facts = HeadFacts(head, 0.0, in_session=self.reviews["in_session"].get(head, []), actions=[])
        ref, _why = pairing.in_session_side(facts)
        if ref is not None and not bad:
            out["in_session"] = seeds._grade(ref.findings, lines, self.row)
        if reasons:
            return {**out, "status": "incomplete", "reasons": reasons}
        reference = None if anchor else variant.get("reference")
        return {**out, "status": _status(out["hits"], reference, out["in_session"])}


def score(
    persona: str,
    variants_path: Path,
    key_path: Path,
    patches: Path | None,
    sheet: Path,
    findings: Path,
    git: Git,
    scorer_path: Path,
) -> dict[str, Any]:
    """Score a variant run sheet against the registered variants file and key; raises ScoreError on a refusal.

    patches is accepted for symmetry with dual_run_seeds; patch files resolve beside the variants file.
    """
    if persona not in REGISTERED or persona not in seeds.REGISTERED:
        raise ScoreError("persona_unregistered")
    try:
        digest, key_digest = seeds.file_sha256(variants_path), seeds.file_sha256(key_path)
    except OSError:
        raise ScoreError("variants_digest_mismatch") from None
    if digest != REGISTERED[persona]:
        raise ScoreError("variants_digest_mismatch")
    if key_digest != seeds.REGISTERED[persona]:
        raise ScoreError("key_digest_mismatch")
    key = seeds.load_key(key_path)
    doc = load_variants(variants_path)
    by_id = {v["variant_id"]: v for v in doc["variants"]}
    runs = _run_rows(sheet, doc["variants"])
    rows, gaps = seeds._read_findings(findings, runs, persona)
    text, row = _registration_row(git, persona)
    scorer = Variants(rows, gaps, row, git, persona)
    last = {str(r["variant_id"]): r for r in runs}
    replaced = [{"variant_id": r["variant_id"], "head": r["head_sha"]} for r in runs if last[str(r["variant_id"])] is not r]
    scored = [scorer.evaluate(key, variants_path, by_id[vid], str(r["head_sha"])) for vid, r in last.items()]
    return {
        "persona": persona,
        "digest_ok": True,
        "scorer_blob": (git("hash-object", str(scorer_path)) or "").strip(),
        "registration_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "judge_tree": registration.tree_hash(git, REF, "scripts/personas/dual_run"),
        "replaced": replaced,
        "variants": scored,
        "breaks": [v["variant_id"] for v in scored if v["status"] == "break"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dual_run_seed_variants", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="verb", required=True)
    digest = sub.add_parser("digest")
    digest.add_argument("--variants", required=True)
    anchors = sub.add_parser("anchors")
    for name in ("variants", "key", "variant-id"):
        anchors.add_argument(f"--{name}", required=True)
    anchors.add_argument("--rev", default="HEAD")
    sc = sub.add_parser("score")
    for name in ("persona", "variants", "key", "patches", "run-sheet", "findings"):
        sc.add_argument(f"--{name}", required=True)
    return parser


def main(argv: list[str] | None = None, git: Git | None = None) -> int:
    args = _parser().parse_args(argv)
    git = git or registration.make_git(ROOT)
    try:
        if args.verb == "digest":
            try:
                print(seeds.file_sha256(Path(args.variants)))
            except OSError:
                raise ScoreError("variants_malformed") from None
        elif args.verb == "anchors":
            path = Path(args.variants)
            variant = next((v for v in load_variants(path)["variants"] if v["variant_id"] == args.variant_id), None)
            if variant is None:
                raise ScoreError("variant_unknown")
            causes = anchor_causes(git, seeds.load_key(Path(args.key)), path, variant, args.rev)
            for line in causes:
                print(line)
            return 1 if causes else 0
        else:
            result = score(
                args.persona,
                Path(args.variants),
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
