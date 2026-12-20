"""The decision_scout alignment measure (rec-5993): missed_noted_share, cite and uptake reads, the scout row only."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import yaml

from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import alignment, count, pairing, plan_pairing, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review
from scripts.roadmap import plan_fingerprint

ROOT = Path(__file__).resolve().parents[2]
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
SCOUT = registration.parse_row(REG_TEXT, "decision_scout")
CRITIC = registration.parse_row(REG_TEXT, "plan_critic")
CODE = registration.parse_row(REG_TEXT, "code_reviewer")
VALID = ("BLOCK", "NO_FLAGS", "FLAGS_FOUND")
PLAN_PATH = "docs/plans/PLAN-decision-scout-dual-run.yaml"
BASE = "b" * 40
TREE = plan_fingerprint.load_tree(ROOT)
REAL_PLAN = yaml.safe_load((ROOT / PLAN_PATH).read_text(encoding="utf-8"))


def fnd(severity: str, kind: str, anchor: str | None) -> Finding:
    return Finding("", None, severity, f"{kind}:{anchor}", kind, anchor)


def rev(ref: str, verdict: str, findings: tuple[Finding, ...] = (), cites: tuple[str, ...] = (), **over: Any) -> Review:
    fields: dict[str, Any] = {"dirty": None, "parsed": True, "valid_verdicts": VALID, "cites": cites}
    fields.update(over)
    return Review(run_ref=ref, verdict=verdict, findings=findings, **fields)


def head(sha: str, at: float, act: list[Review], ins: list[Review], **over: Any) -> HeadFacts:
    return HeadFacts(sha=sha, committed_at=at, in_session=ins, actions=act, actions_created_at=at + 1, base_sha=BASE, **over)


def pr(number: int, heads: list[HeadFacts], paths: tuple[str, ...] = (PLAN_PATH,), **over: Any) -> PrFacts:
    fields: dict[str, Any] = {
        "branch": "claude/x",
        "state": "closed",
        "merged_at": heads[-1].committed_at + 50,
        "closed_at": heads[-1].committed_at + 50,
        "changed_paths": paths,
    }
    fields.update(over)
    return PrFacts(number=number, heads=heads, **fields)


def ctx(row: Any) -> pairing.Context:
    return pairing.Context(row, ("claude/",), lambda _t: "enabled")


def scout_pr(number: int, ins: Review, act: Review, plan_cites: tuple[str, ...], text: str | None) -> PrFacts:
    h = head(f"h{number}", 100.0 * number, [act], [ins], subject_key=f"k{number}", plan_cites=plan_cites)
    return pr(number, [h], final_plan_text=text)


def read_back(prs: list[PrFacts], row: Any, persona: str) -> dict[str, Any]:
    outcomes = tool.pair_window(prs, ctx(row))
    reg = registration.Registration(persona, row, "0" * 64, ())
    return tool.read_back(
        lambda *a: "", reg, outcomes, window={"from": "d", "to": "d"}, until=10_000.0, main_resets=[], judge_tree=None
    )


def test_scout_alignment_shares_in_read_back() -> None:
    cite_only = scout_pr(
        1,
        rev("i1", "NO_FLAGS", (fnd("WARN", "contradiction", "dec:229"),), ("dec:229",)),
        rev("a1", "NO_FLAGS", (), ("dec:229", "dec:300")),
        ("dec:221", "dec:229"),
        "Decision 229 applies here",
    )
    missed = scout_pr(
        2,
        rev("i2", "NO_FLAGS", (fnd("NOTE", "contradiction", "dec:117"),), ("dec:117",)),
        rev("a2", "NO_FLAGS"),
        ("dec:117",),
        "nothing named",
    )
    out = read_back([cite_only, missed], SCOUT, "decision_scout")
    block = out["alignment"]
    assert block["missed_noted_share"] == 0.5
    assert block["missed_noted_share_noted"] == 0.5
    assert block["cite_retention"] == 0.5
    assert block["actions_novel_cites"] == {"total": 1, "inputs": 1}
    assert block["uptake_coverage"] == 1.0
    assert block["denominators"]["taken_up"] == 1
    assert out["missed_tracked_share"] == 0.5
    per_pr = {p["change_id"]: p["heads"][0]["alignment"] for p in out["prs"]}
    assert sorted(a["missed_noted"] for a in per_pr.values()) == [0, 1]
    assert SCOUT.ceilings["missed_noted_share"] == 0.30
    assert SCOUT.alignment_severities == [
        {"kind": "contradiction", "severity": "WARN"},
        {"kind": "contradiction", "severity": "NOTE"},
        {"kind": "roadmap", "severity": "CONFLICT"},
        {"kind": "roadmap", "severity": "CITE"},
    ]
    assert "missed_noted_share" in out["validity"]["breached_ceilings"]
    assert out["ceilings"]["missed_noted_share"] == 0.5


def test_window_alignment_skips_inputs_without_alignment_detail() -> None:
    assert alignment.window_alignment([None])["missed_noted_share"] is None
    assert alignment.window_alignment([])["uptake_coverage"] is None


def _judge(ins: Review, act: Review, cites: tuple[str, ...] | None = (), text: str | None = None) -> dict[str, Any]:
    return alignment.judge_alignment(ins, act, SCOUT, cites, text)


def test_alignment_targets_cover_by_any_severity_or_cite() -> None:
    warn = rev("i", "NO_FLAGS", (fnd("WARN", "contradiction", "dec:229"),))
    assert _judge(warn, rev("a", "NO_FLAGS", (fnd("NOTE", "contradiction", "dec:229"),)))["missed_noted"] == 0
    conflict = rev("i", "NO_FLAGS", (fnd("CONFLICT", "roadmap", "T4.30"),))
    assert _judge(conflict, rev("a", "NO_FLAGS", (fnd("RELATED", "roadmap", "T4.30"),)))["missed_noted"] == 0
    assert _judge(rev("i", "NO_FLAGS", (fnd("WARN", "spirit", "dec:5"),)), rev("a", "NO_FLAGS"))["noted"] == 0
    assert _judge(warn, rev("a", "NO_FLAGS", (), ("dec:229#cl.4",)))["missed_noted"] == 0
    assert _judge(warn, rev("a", "NO_FLAGS"))["missed_noted"] == 1
    assert _judge(rev("i", "NO_FLAGS", (fnd("NOTE", "contradiction", None),)), rev("a", "NO_FLAGS"))["noted"] == 0
    novel = _judge(warn, rev("a", "NO_FLAGS", (), ("dec:229#x", "dec:9")), ("dec:229",))
    assert novel["novel_cites"] == 1
    assert _judge(warn, rev("a", "NO_FLAGS", (), ("dec:9",)), None)["novel_cites"] is None
    ns = rev("i", "NO_FLAGS", (fnd("NOTE", "contradiction", "NS.6"),))
    assert _judge(ns, rev("a", "NO_FLAGS"), (), "NS.6 mission")["taken_up"] == 0
    assert _judge(warn, rev("a", "NO_FLAGS"), (), None)["taken_up"] is None
    short = alignment.named
    assert not short("dec:22", "see dec:229")
    assert short("dec:231", "Decision\n  231 holds")
    assert short("dec:166", "Decisions 128, 166 apply")
    assert short("dec:104", "Decisions 80/104/124")
    assert short("dec:124", "Decisions 80 and 124")
    assert not short("dec:12", "Decisions 128, 166")
    assert short("dec:117", ("x" * 200) + " dec:117 " + ("y" * 200))
    assert short("roadmap:T4.30", "phase T4.30 done") and not short("roadmap:T4.3", "phase T4.30 done")


def test_other_rows_read_back_unchanged() -> None:
    assert CODE.alignment_severities == [] and CRITIC.alignment_severities == []
    scout = scout_pr(
        1,
        rev("i", "NO_FLAGS", (fnd("WARN", "contradiction", "dec:229"),)),
        rev("a", "NO_FLAGS"),
        (),
        "x",
    )
    assert "alignment" in tool.pair_window([scout], ctx(SCOUT))[0].heads[0].detail
    critic_head = head("c1", 100.0, [rev("a", "PROCEED", valid_verdicts=("PROCEED", "REVISE"))], [], subject_key="k")
    critic_head.in_session = [rev("i", "PROCEED", valid_verdicts=("PROCEED", "REVISE"))]
    critic_pr = pr(7, [critic_head])
    out = read_back([critic_pr], CRITIC, "plan_critic")
    assert "alignment" not in out and "missed_noted_share" not in out["ceilings"]
    assert all("alignment" not in h for p in out["prs"] for h in p["heads"])
    code_head = head(
        "d1",
        100.0,
        [rev("litellm:gha:1/1/r", "PROCEED", valid_verdicts=("PROCEED", "REVISE"))],
        [rev("i", "PROCEED", valid_verdicts=("PROCEED", "REVISE"), dirty=False)],
    )
    outcomes = tool.pair_window([pr(8, [code_head], ())], ctx(CODE))
    assert "alignment" not in outcomes[0].heads[0].detail
    reads = count.count_window(outcomes, CODE, None, [], 10_000.0)
    assert reads.alignment is None and "missed_noted_share" not in reads.ceilings


def _doc(marker: str) -> dict[str, Any]:
    doc = dict(REAL_PLAN)
    doc["context"] = [
        f"{marker} body",
        "Decision-scout r2 NO_FLAGS CITE dec:900",
        "Decision scout r1 FLAGS dec:901",
        "Scout r3: dec:902",
        "Scout dispositions: dec:903",
        "Long item " + "z" * 120 + " Decision\n231 tail",
    ]
    return doc


def _text(doc: dict[str, Any], fp: str | None) -> str:
    out = dict(doc)
    out["gate_rounds"] = [{"gate": "decision-scout", "round": 1, "verdict": "NO_FLAGS", "scout_input_fingerprint": fp}]
    return yaml.safe_dump(out, width=60)


def test_enrich_sets_plan_cites_and_final_plan_text() -> None:
    first, last = _doc("FIRSTHEAD"), _doc("LASTHEAD")
    fp = plan_fingerprint.fingerprint(plan_fingerprint.projection(first, TREE))
    texts = {"h1": _text(first, fp), "h2": _text(last, "v1:" + "0" * 64)}

    def show(rev_: str, path: str) -> str | None:
        return texts.get(rev_) if path == PLAN_PATH else None

    cited = int(REAL_PLAN["cites"][0].removeprefix("dec:").split("#")[0])
    moved = dataclasses.replace(TREE, decision_hashes={**TREE.decision_hashes, cited: "moved"})

    def trees(sha: str) -> plan_fingerprint.Tree:
        return moved if sha == "h2" else TREE

    facts = pr(1, [head("h1", 100.0, [], []), head("h2", 200.0, [], [])])
    plan_pairing.enrich(facts, SCOUT, "decision_scout", show, trees, {})
    expected = tuple(sorted({c.split("#")[0] for c in REAL_PLAN["cites"]}))
    assert facts.heads[0].plan_cites == expected
    assert facts.heads[1].skip_reason == "stale_scout" and facts.heads[1].plan_cites == ()
    body = facts.final_plan_text or ""
    assert "LASTHEAD" in body and "FIRSTHEAD" not in body
    assert "v1:" + "0" * 64 not in body and fp not in body
    assert not any(f"dec:{n}" in body for n in (900, 901, 902, 903))
    assert "z" * 120 + " Decision\n231 tail" in body
    assert alignment.named("dec:231", body)
    bad = pr(2, [head("h3", 100.0, [], [])])
    plan_pairing.enrich(bad, SCOUT, "decision_scout", lambda r, p: ": : [" if p == PLAN_PATH else None, lambda _b: TREE, {})
    assert bad.final_plan_text is None
    other = pr(3, [head("h1", 100.0, [], [])])
    plan_pairing.enrich(other, CRITIC, "plan_critic", show, lambda _b: TREE, {})
    assert other.heads[0].plan_cites == () and other.final_plan_text is None
    assert plan_pairing.plan_cites({"cites": ["dec:229#x", "dec:229"]}, TREE) == ("dec:229",)
    assert plan_pairing.plan_cites({"cites": ["bad"]}, TREE) is None
