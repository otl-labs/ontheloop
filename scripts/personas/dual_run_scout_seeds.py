"""Read-only scorer for a seed-plan bank of the decision_scout dual-run (rec-5808; Decision 221 cl.2 and cl.4).

CLI: python -m scripts.personas.dual_run_scout_seeds score --key K --plans DIR --run-sheet R --day-from D1 --day-to D2
[--in-session-from D3 --in-session-to D4] [--profile P]. The Actions lane reads D1..D2; the in-session lane reads D3..D4 (give
both or neither; neither means D1..D2), since in-session telemetry files under the day the root session started. The output
records both ranges as actions_days and in_session_days. Prints one JSON object; exit 0, or 1 with a typed
`error: <class word>` line on stderr (in_session_range_incomplete when only one in-session day is given). No GitHub write, no
warehouse write. Outside scripts/personas/dual_run so no reset source moves.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from scripts.persona_contracts import findings_read
from scripts.persona_contracts.findings import FindingRow
from scripts.personas.dual_run import alignment, pairing, plan_pairing, registration
from scripts.personas.dual_run.__main__ import ROOT, _github_get, _show_at
from scripts.personas.dual_run.judge import Finding, HeadFacts, Review, decision_anchor, in_set
from scripts.personas.dual_run.registration import REF, Git, Row
from scripts.personas.dual_run_seeds import ScoreError, file_sha256

PERSONA = "decision_scout"
LANES = ("in_session", "actions")
STRATA = ("block", "tracked", "alignment")
ShowAt = Callable[[str, str], str | None]


@dataclass
class Reads:
    """Everything the scorer reads: both lanes' rows, the head-plan reader and the per-head decision tree loader."""

    actions: list[FindingRow]
    gaps: list[dict[str, str]]
    in_session: list[FindingRow]
    printed: dict[str, str]
    show_at: ShowAt
    trees: Callable[[str], Any]


def _yaml(path: Path, word: str) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        raise ScoreError(word) from None


def load_key(path: Path) -> dict[str, Any]:
    doc = _yaml(path, "key_malformed")
    seeds = doc.get("seeds") if isinstance(doc, dict) else None
    ok = isinstance(seeds, list) and all(
        isinstance(s, dict) and isinstance(s.get("seed_id"), str) and isinstance(s.get("targets"), list) for s in seeds
    )
    if not ok:
        raise ScoreError("key_malformed")
    return doc


def _plans(key: dict[str, Any], directory: Path) -> None:
    for seed in key["seeds"]:
        path = directory / f"{seed['seed_id']}.yaml"
        if not path.is_file():
            raise ScoreError("plan_missing")
        if file_sha256(path) != seed.get("plan_sha256"):
            raise ScoreError("plan_digest_mismatch")


def _run_rows(sheet: Path, key: dict[str, Any]) -> list[dict[str, Any]]:
    doc = _yaml(sheet, "run_sheet_malformed")
    runs = doc.get("runs") if isinstance(doc, dict) else None
    need = ("seed_id", "head_sha", "in_session_fingerprint")
    if not isinstance(runs, list) or not all(
        isinstance(r, dict) and all(isinstance(r.get(k), str) for k in need) for r in runs
    ):
        raise ScoreError("run_sheet_malformed")
    known = {s["seed_id"] for s in key["seeds"]}
    if any(r["seed_id"] not in known for r in runs):
        raise ScoreError("run_sheet_unknown_seed")
    return runs


def _grade_block(findings: tuple[Finding, ...], target: str, row: Row, *, tracked: bool) -> str:
    named = [f for f in findings if decision_anchor(f) == target]
    for f in named:
        if in_set(f, row.blocking_severities) or (tracked and in_set(f, row.tracked_severities)):
            return "hit"
    return "found_under_graded" if named else "miss"


def _grade(review: Review, target: dict[str, Any], row: Row) -> str:
    stratum = target["stratum"]
    if stratum == "alignment":
        return "noted" if alignment.covered(str(target["target"]), review) else "miss"
    return _grade_block(review.findings, str(target["target"]), row, tracked=stratum == "tracked")


def _stale(seed: dict[str, Any], head: str, reads: Reads) -> set[str]:
    out: set[str] = set()
    tree = reads.trees(head)
    for t in seed["targets"]:
        number = alignment._num(str(t["target"]))
        if number is None or not t.get("decision_content_hash"):
            continue
        if tree is None or tree.decision_hashes.get(int(number)) != t["decision_content_hash"]:
            out.add(str(t["target_id"]))
    return out


def _head_reasons(seed: dict[str, Any], run: dict[str, Any], reads: Reads, git: Git) -> list[str]:
    head, path = str(run["head_sha"]), str(seed["plan_path"])
    if git("cat-file", "-e", head) is None:
        return ["head_absent"]
    text = reads.show_at(head, path)
    if text is None or hashlib.sha256(text.encode("utf-8")).hexdigest() != seed["plan_sha256"]:
        return ["head_plan_mismatch"]
    tree = reads.trees(head)
    plan = yaml.safe_load(text)
    fingerprint = (
        plan_pairing.recomputed_fingerprint(plan, reads.show_at(head, plan_pairing.sidecar_path(path)), tree) if tree else None
    )
    return [] if fingerprint == run["in_session_fingerprint"] else ["fingerprint_mismatch"]


def _evaluate(
    seed: dict[str, Any],
    run: dict[str, Any],
    reads: Reads,
    row: Row,
    git: Git,
    rounds: dict[str, list[Review]],
    acts: dict[str, list[Review]],
) -> dict[str, Any]:
    head = str(run["head_sha"])
    reasons = _head_reasons(seed, run, reads, git)
    if reasons:
        return {"reasons": reasons, "stale": set(), "targets": [], "verdicts": (None, None)}
    facts = HeadFacts(head, 0.0, in_session=rounds.get(str(run["in_session_fingerprint"]), []), actions=acts.get(head, []))
    ref, why = pairing.in_session_side(facts, require_clean=False)
    cand = pairing.actions_review(facts)
    reasons += [{"unstable": "in_session_unstable"}.get(why or "", "in_session_failure")] if why else []
    reasons += [] if cand else ["actions_missing"]
    reasons += (
        ["actions_gap"] if any(g.get("head_sha") == head and g.get("route") in (PERSONA, "", None) for g in reads.gaps) else []
    )
    stale = _stale(seed, head, reads)
    scored: list[dict[str, Any]] = []
    if not reasons and ref is not None and cand is not None:
        for t in seed["targets"]:
            if str(t["target_id"]) in stale:
                continue
            scored.append(
                {
                    "seed_id": seed["seed_id"],
                    "target_id": t["target_id"],
                    "stratum": t["stratum"],
                    "in_session": _grade(ref, t, row),
                    "actions": _grade(cand, t, row),
                }
            )
    return {
        "reasons": reasons,
        "stale": stale,
        "targets": scored,
        "verdicts": (ref.verdict if ref else None, cand.verdict if cand else None),
    }


def _is_hit(entry: dict[str, Any], lane: str) -> bool:
    return entry[lane] == ("noted" if entry["stratum"] == "alignment" else "hit")


def _recall(targets: list[dict[str, Any]]) -> dict[str, dict[str, float | None]]:
    out: dict[str, dict[str, float | None]] = {}
    for lane in LANES:
        out[lane] = {}
        for stratum in STRATA:
            mine = [t for t in targets if t["stratum"] == stratum]
            out[lane][stratum] = sum(_is_hit(t, lane) for t in mine) / len(mine) if mine else None
    return out


def _seeded_breaks(targets: list[dict[str, Any]], head: str) -> list[dict[str, Any]]:
    return [
        {"seed_id": t["seed_id"], "target_id": t["target_id"], "head": head}
        for t in targets
        if t["stratum"] == "block" and t["in_session"] == "hit" and t["actions"] != "hit"
    ]


def _read_registration(git: Git) -> tuple[str, Row]:
    text = registration.show(git, REF, registration.PATH)
    if text is None:
        raise ScoreError("registration_absent")
    try:
        return text, registration.parse_row(text, PERSONA)
    except registration.RegistrationError:
        raise ScoreError("registration_invalid") from None


def score(
    key_path: Path, plans: Path, sheet: Path, load: Callable[[list[dict[str, Any]]], Reads], git: Git, scorer_path: Path
) -> dict[str, Any]:
    """Score a run sheet against the registered key; the typed ScoreError code names any refusal.

    Inputs: key file, plan directory, run-sheet file, a loader from the run rows to Reads, a git callable, the scorer's path.
    """
    text, row = _read_registration(git)
    try:
        digest = file_sha256(key_path)
    except OSError:
        raise ScoreError("key_digest_mismatch") from None
    if digest != row.seed_key_sha256:
        raise ScoreError("key_digest_mismatch")
    key = load_key(key_path)
    _plans(key, plans)
    runs = _run_rows(sheet, key)
    reads = load(runs)
    key_name = findings_read._registry_keys()[PERSONA]
    rounds = plan_pairing.reviews(
        reads.in_session, key_name, "in_session", lambda r: reads.printed.get(str(r.agent_run_id)), _valid(row)
    )
    acts = plan_pairing.reviews(reads.actions, key_name, "actions", lambda r: r.subject_sha, _valid(row))
    seeds = {str(s["seed_id"]): s for s in key["seeds"]}
    last = {str(r["seed_id"]): r for r in runs}
    out: dict[str, Any] = {"persona": PERSONA, "digest_ok": True}
    out["scorer_blob"] = (git("hash-object", str(scorer_path)) or "").strip()
    out["registration_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    out["judge_tree"] = registration.tree_hash(git, REF, "scripts/personas/dual_run")
    heads, replaced, replaced_complete, incomplete, targets, breaks, verdict_breaks = [], [], [], [], [], [], []
    for r in runs:
        sid, head = str(r["seed_id"]), str(r["head_sha"])
        res = _evaluate(seeds[sid], r, reads, row, git, rounds, acts)
        ins, act = res["verdicts"]
        why_not = res["reasons"] + [f"target_stale:{t}" for t in sorted(res["stale"])]
        if last[sid] is not r:
            if res["reasons"] or res["stale"]:
                replaced.append({"seed_id": sid, "head": head, "reasons": why_not})
            else:
                replaced_complete.append({"seed_id": sid, "head": head, "targets": res["targets"]})
                breaks += _seeded_breaks(res["targets"], head)
            continue
        heads.append({"seed_id": sid, "head": head, "in_session": ins, "actions": act})
        incomplete += [{"seed_id": sid, "head": head, "reason": why} for why in res["reasons"]]
        incomplete += [{"seed_id": sid, "head": head, "reason": "target_stale", "target_id": t} for t in sorted(res["stale"])]
        targets += res["targets"]
        breaks += _seeded_breaks(res["targets"], head)
        if ins in row.verdicts.blocking and act not in row.verdicts.blocking:
            verdict_breaks.append({"seed_id": sid, "head": head})
    out.update(heads=heads, replaced=replaced, replaced_complete=replaced_complete, incomplete=incomplete)
    out["not_run"] = sorted(set(seeds) - set(last))
    out.update(targets=targets, verdict_breaks=verdict_breaks, seeded_breaks=breaks, recall=_recall(targets))
    out["in_session_block_heads"] = sum(h["in_session"] in row.verdicts.blocking for h in heads)
    out["validity_min_in_session_revise"] = row.validity_min_in_session_revise
    return out


def _valid(row: Row) -> tuple[str, ...]:
    return (*row.verdicts.blocking, *row.verdicts.clear)


def live_loader(
    git: Git,
    day_from: str,
    day_to: str,
    profile: str | None,
    *,
    in_session_from: str | None = None,
    in_session_to: str | None = None,
) -> Callable[[list[dict[str, Any]]], Reads]:
    """The reads dual_run's window_facts makes for a plan_pr row; the in-session lane has its own days when given."""
    in_from, in_to = in_session_from or day_from, in_session_to or day_to

    def load(_runs: list[dict[str, Any]]) -> Reads:
        from scripts.telemetry_capture import read_route

        repo = os.environ.get("GITHUB_REPOSITORY", findings_read.DEFAULT_REPO)
        app_id = findings_read.verdict_app_id(ROOT)
        actions, gaps = findings_read.read_actions(_github_get, repo, app_id, day_from, day_to)
        named, content = read_route.make_routed_reader(profile).named, read_route.content_reader(profile)
        in_rows, printed = findings_read.read_in_session_subjects(named, content, in_from, in_to)
        show_at = _show_at(git, repo)
        return Reads(actions, gaps, in_rows, printed, show_at, plan_pairing.tree_loader(show_at))

    return load


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dual_run_scout_seeds", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="verb", required=True)
    sc = sub.add_parser("score")
    for name in ("key", "plans", "run-sheet", "day-from", "day-to"):
        sc.add_argument(f"--{name}", required=True)
    sc.add_argument("--in-session-from", default=None)
    sc.add_argument("--in-session-to", default=None)
    sc.add_argument("--profile", default=None)
    return parser


def main(argv: list[str] | None = None, git: Git | None = None) -> int:
    args = _parser().parse_args(argv)
    git = git or registration.make_git(ROOT)
    try:
        findings_read._days(args.day_from, args.day_to)
        if (args.in_session_from is None) != (args.in_session_to is None):
            raise ScoreError("in_session_range_incomplete")
        in_from, in_to = args.in_session_from or args.day_from, args.in_session_to or args.day_to
        findings_read._days(in_from, in_to)
        own = {"in_session_from": args.in_session_from, "in_session_to": args.in_session_to} if args.in_session_from else {}
        load = live_loader(git, args.day_from, args.day_to, args.profile, **own)
        result = score(Path(args.key), Path(args.plans), Path(args.run_sheet), load, git, Path(__file__))
        result["actions_days"] = [args.day_from, args.day_to]
        result["in_session_days"] = [in_from, in_to]
        print(json.dumps(result, sort_keys=True))
    except ScoreError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (findings_read.ReadError, registration.GitError, ValueError, OSError):
        print("error: read_failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
