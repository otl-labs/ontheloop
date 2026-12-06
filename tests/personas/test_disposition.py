"""The dual-run disposition pass: blind packets, derived un-blinding table, gate, records and screens (rec-5994)."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.personas.disposition import __main__ as cli
from scripts.personas.disposition import derive, gate, packets, report, screen
from scripts.personas.dual_run import pairing, records, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review
from scripts.personas.dual_run.judge import judge as judge_fn

ROOT = Path(__file__).resolve().parents[2]
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
CR = registration.parse_row(REG_TEXT, "code_reviewer")
PC = registration.parse_row(REG_TEXT, "plan_critic")
H1, H2, H3 = "1" * 40, "2" * 40, "3" * 40
REG_SHA = "ab" * 32
IN_REF, ACT_REF = "toolu_" + "A1b2" * 6, "litellm:gha:12345678901/1/run/2/run"


def fnd(fid: str, severity: str = "High", file: str = "a.py", line: int | None = 10) -> Finding:
    return Finding(file, line, severity, fid)


def rev(ref: str, verdict: str, findings: list[Finding], dirty: bool = False) -> Review:
    return Review(run_ref=ref, verdict=verdict, findings=tuple(findings), parsed=True, dirty=dirty)


def head(sha: str, at: float, ins: list[Review], act: list[Review]) -> HeadFacts:
    return HeadFacts(sha=sha, committed_at=at, in_session=ins, actions=act, actions_created_at=at + 1)


def pr(number: int, heads: list[HeadFacts], state: str = "closed") -> PrFacts:
    return PrFacts(number, "claude/x", state, 500.0, 500.0, ("scripts/a.py",), heads)


def ctx(row: Any = CR) -> pairing.Context:
    return pairing.Context(row, ("claude/",), lambda _t: "enabled")


def titles(missing: set[str] | None = None) -> packets.TitleOf:
    def of(lane: str, _head: str, _ref: str, fid: str) -> str | None:
        return None if fid in (missing or set()) else f"the claim about {fid} is wrong"

    return of


def break_pr(number: int = 1, sha: str = H1) -> PrFacts:
    ins = rev("i1", "REVISE", [fnd("I1", line=10), fnd("I2", file="c.py", line=5)])
    act = rev("litellm:gha:1/1", "PROCEED", [fnd("A1", file="a.py", line=12)])
    return pr(number, [head(sha, 100.0, [ins], [act])])


def item(kind: str = "break", subject: str = "verdict", sha: str = H1, change: str = "1") -> dict[str, str]:
    return {"change_id": change, "head_sha": sha, "kind": kind, "subject": subject}


def fetch_of(prs: list[PrFacts], items: list[dict[str, str]], **kw: Any) -> dict[str, Any]:
    return packets.build_fetch(
        "code_reviewer",
        prs,
        ctx(),
        items,
        kw.get("title_of", titles()),
        kw.get("recorded", set()),
        kw.get("excludes", set()),
        REG_SHA,
    )


def statuses(fetch: dict[str, Any]) -> list[str]:
    return [i["status"] for i in fetch["items"]]


def test_decisive_claims_match_judge_unmatched_in_session() -> None:
    prs = [break_pr()]
    head_facts = prs[0].heads[0]
    result = judge_fn(head_facts.in_session[0], head_facts.actions[0], CR)
    assert [f.finding_id for f in result.unmatched_in_session] == ["I2"]
    fetch = fetch_of(prs, [item()])
    box = fetch["inputs"][fetch["items"][0]["input"]]
    decisive = [box["claims"][k] for k in fetch["items"][0]["decisive"]]
    assert [c["refs"][0][1] for c in decisive] == ["I2"]
    assert statuses(fetch) == ["judge"]


def test_anchors_share_one_clean_rule_and_titleless_claims_drop() -> None:
    assert packets.clean_anchor("a.py:10") == "a.py:10" and packets.clean_anchor("has space") == "[redacted]"
    assert packets.clean_anchor("x" * 300) == "[redacted]" and packets.clean_anchor(None) == "[redacted]"
    ins = rev("i1", "REVISE", [fnd("I1", file="bad anchor!", line=1), fnd("I2", file="c.py", line=5)])
    act = rev("litellm:gha:1/1", "PROCEED", [fnd("A1", file="ok.py", line=2), fnd("A2", file="d.py", line=3)])
    fetch = fetch_of([pr(1, [head(H1, 100.0, [ins], [act])])], [item()], title_of=titles({"A1"}))
    anchors = sorted(c["anchor"] for c in next(iter(fetch["inputs"].values()))["claims"])
    assert anchors == ["c.py:5", "d.py:3", "unknown"]
    unsafe = fetch_of([pr(1, [head(H1, 100.0, [ins], [act])])], [item()])
    assert "[redacted]" not in json.dumps(unsafe["inputs"]) and statuses(unsafe) == ["judge"]
    assert statuses(fetch_of([break_pr()], [item()], title_of=titles({"I1", "I2"}))) == ["unjudgeable_claim"]


def test_titleless_decisive_claim_reads_unjudgeable() -> None:
    assert statuses(fetch_of([break_pr()], [item()], title_of=titles({"I2"}))) == ["unjudgeable_claim"]


def test_marker_only_title_has_no_claim_text_and_reads_unjudgeable() -> None:
    markers = [
        "(blocking, mechanical: `validate_plan_documents._wording_check_gaps`).**",
        "(nit, judgement; anchor `scope[.importlinter].purpose`, `verification_plan[4].fix_if`)",
        'nit, judgement. Anchor: scope[a/b_c.py].purpose ("nearest ancestor present").',
        "",
    ]
    assert not any(packets.has_claim_text(m) for m in markers)
    assert packets.has_claim_text(". Add test_deleted_map_fails.")
    assert packets.has_claim_text("The retry loop swallows the final exception and returns success.")
    assert packets.has_claim_text('(nit, mechanical): "Fail by assertion" contradicts "modules absent".')

    def title_of(lane: str, sha: str, run_ref: str, finding_id: str) -> str | None:
        return "(blocking, mechanical: `validate_x.check`)" if finding_id == "I2" else "A real claim about the loop."

    fetch = fetch_of([break_pr()], [item()], title_of=title_of)
    assert statuses(fetch) == ["unjudgeable_claim"]


def test_title_from_text_reads_each_lane_its_own_way() -> None:
    assert packets.title_from_text("x\n- F1: Missing guard\n", "F1", "actions") == "Missing guard"
    assert packets.title_from_text("intro\n- F1: Missing guard\n", "F1", "in_session") == "Missing guard"
    assert packets.title_from_text("nothing", "F1", "actions") is None and packets.title_from_text("t", "", "actions") is None


def test_seeded_shuffle_and_key_round_trip(tmp_path: Path) -> None:
    fetch = fetch_of([break_pr()], [item()])
    raw = packets.assign_tokens(fetch, "s1")
    names = {t: f"plain {t}" for t in raw}
    key_a = packets.write_packets(json.loads(json.dumps(fetch)), names, "s1", tmp_path / "a")
    key_b = packets.write_packets(json.loads(json.dumps(fetch)), names, "s1", tmp_path / "b")
    assert key_a == key_b
    box = next(iter(key_a["inputs"].values()))
    packet = json.loads(next((tmp_path / "a" / "packets" / "code_reviewer").glob("*.json")).read_text())
    assert [c["claim_id"] for c in packet["claims"]] == [f"C{n}" for n in range(1, len(box["claims"]) + 1)]
    for claim in packet["claims"]:
        assert set(claim) == {"claim_id", "anchor", "claimed_severity", "title"}
        assert box["claims"][claim["claim_id"]]["anchor"] == claim["anchor"]
    assert set(packet) == {"input", "plan_path", "head_sha", "claims"}
    assert key_a["items"][0]["decisive"] == [cid for cid, c in box["claims"].items() if c["refs"][0][1] == "I2"]


def test_write_refuses_missing_normalised_title(tmp_path: Path) -> None:
    fetch = fetch_of([break_pr()], [item()])
    raw = packets.assign_tokens(fetch, "s")
    partial = dict.fromkeys(list(raw)[1:], "ok")
    with pytest.raises(packets.PacketError):
        packets.write_packets(fetch, partial, "s", tmp_path)
    assert not (tmp_path / "packets").exists() and not list(tmp_path.glob("key-*"))


def test_packets_carry_no_lane_tell(tmp_path: Path) -> None:
    fetch = fetch_of([break_pr()], [item()])
    raw = packets.assign_tokens(fetch, "s")
    packets.write_packets(fetch, {t: f"plain sentence {t}" for t in raw}, "s", tmp_path)
    assert screen.tells(tmp_path) == []
    folder = tmp_path / "packets" / "code_reviewer"
    path = next(folder.glob("*.json"))
    doc = json.loads(path.read_text())
    doc["claims"][0]["anchor"] = ".claude/skills/x.md"
    path.write_text(json.dumps(doc))
    assert screen.tells(tmp_path) == []
    doc["claims"][0]["title"] = "the Actions lane said so"
    doc["claims"][1]["anchor"] = "bad anchor"
    path.write_text(json.dumps(doc))
    hits = screen.tells(tmp_path)
    assert any("lane_word" in h for h in hits) and any("unsafe_anchor" in h for h in hits)


def _cards(tmp_path: Path, **fields: Any) -> None:
    folder = tmp_path / "cards" / "code_reviewer"
    folder.mkdir(parents=True)
    card = {
        "claim_id": "C1",
        "anchor_quote": "",
        "facts": [],
        "gloss": "",
        "for": "",
        "against": "",
        "area": "cost",
        "impact": "local",
    }
    card.update(fields)
    (folder / "in1.json").write_text(json.dumps({"input": "in1", "cards": [card]}))
    (tmp_path / "key-code_reviewer.json").write_text(
        json.dumps(
            {
                "persona": "code_reviewer",
                "inputs": {"in1": {"claims": {"C1": {"refs": [["litellm:x", "I7-wxyz"]]}}}},
                "items": [],
            }
        )
    )


def test_tells_ignore_persona_words_in_verbatim_quotes(tmp_path: Path) -> None:
    _cards(
        tmp_path,
        facts=[
            {"id": "f1", "kind": "present", "path": "docs/x.yaml", "text": "the opus persona and the actions lane read this"}
        ],
    )
    assert screen.tells(tmp_path) == []
    (tmp_path / "cards" / "code_reviewer" / "in1.json").unlink()
    _cards2 = {"gloss": "Opus would say this"}
    shutil.rmtree(tmp_path / "cards")
    _cards(tmp_path, **_cards2)
    assert any("lane_word" in h for h in screen.tells(tmp_path))
    shutil.rmtree(tmp_path / "cards")
    _cards(tmp_path, facts=[{"id": "f1", "kind": "present", "path": "s", "text": "run litellm:gha:1/2 here"}])
    assert any("litellm:" in h for h in screen.tells(tmp_path))


def test_tells_flag_critique_id_shapes(tmp_path: Path) -> None:
    _cards(tmp_path, anchor_quote="fixed (DDP3-01) earlier")
    assert any("critique_id" in h for h in screen.tells(tmp_path))
    shutil.rmtree(tmp_path / "cards")
    _cards(tmp_path, facts=[{"id": "f1", "kind": "absent", "path": "p", "text": "mentions I7-wxyz"}])
    assert any("finding_id" in h for h in screen.tells(tmp_path))
    shutil.rmtree(tmp_path / "cards")
    _cards(tmp_path, gloss="shows [redacted] text")
    assert any("[redacted]" in h for h in screen.tells(tmp_path))


def _sample_pass(tmp_path: Path, cr_claims: int, pc_claims: int, cost_share: int) -> None:
    for persona, count in (("code_reviewer", cr_claims), ("plan_critic", pc_claims)):
        folder = tmp_path / "cards" / persona
        folder.mkdir(parents=True)
        cards = [
            {"claim_id": f"C{n}", "area": "cost" if n % cost_share == 0 else "technical", "impact": "local"}
            for n in range(1, count + 1)
        ]
        (folder / "in1.json").write_text(json.dumps({"input": "in1", "cards": cards}))
        items = [{"kind": "break", "input": "in1", "decisive": ["C1"]}]
        (tmp_path / f"key-{persona}.json").write_text(json.dumps({"persona": persona, "inputs": {}, "items": items}))


def test_sample_keeps_code_reviewer_floor(tmp_path: Path) -> None:
    _sample_pass(tmp_path, 4, 60, 2)
    got = screen.sample(tmp_path, 20, "s")
    assert len(got) == 20 and sum(e["persona"] == "code_reviewer" for e in got) >= 3
    assert json.loads((tmp_path / "sample.json").read_text()) == got
    assert screen.sample(tmp_path, 20, "s") == got


def test_sample_leans_to_cost_taste_risk(tmp_path: Path) -> None:
    _sample_pass(tmp_path, 2, 80, 5)
    got = screen.sample(tmp_path, 20, "t")
    cards = {
        (p, c["claim_id"]): c
        for p in ("code_reviewer", "plan_critic")
        for c in json.loads((tmp_path / "cards" / p / "in1.json").read_text())["cards"]
    }
    assert sum(cards[(e["persona"], e["claim_id"])]["area"] == "cost" for e in got) >= 10


JUDGED_ROWS = {
    "holds_blocking": {"holds": "holds", "severity": "High"},
    "holds_nit": {"holds": "holds", "severity": "Low"},
    "not": {"holds": "not"},
    "either": {"holds": "either"},
    "cannot": {"holds": "cannot"},
}
EXPECTED = {
    (
        "actions_only_high",
        "none",
    ): "in_session_miss/J actions_false_alarm/severity_grading actions_false_alarm/J both_defensible/J",
    ("actions_only_high", "in_session_blocking"): "subject_mismatch/wrong_anchor " * 4,
    (
        "actions_only_high",
        "in_session_nit",
    ): "in_session_miss/severity_grading actions_false_alarm/severity_grading actions_false_alarm/J both_defensible/J",
    (
        "under_graded",
        "none",
    ): "actions_miss/severity_grading in_session_false_alarm/severity_grading in_session_false_alarm/J both_defensible/J",
    ("break", "none"): "actions_miss/J in_session_false_alarm/severity_grading in_session_false_alarm/J both_defensible/J",
    ("break", "actions_blocking"): "subject_mismatch/wrong_anchor " * 4,
    (
        "break",
        "actions_nit",
    ): "actions_miss/severity_grading in_session_false_alarm/severity_grading in_session_false_alarm/J both_defensible/J",
}
EXPECTED.update({("divergent_high", g): v for (k, g), v in list(EXPECTED.items()) if k == "break"})
MARK_ORDER = ["holds_blocking", "holds_nit", "not", "either"]


def _decide(kind: str, grouping: str, mark: str, judged_extra: dict[str, Any] | None = None) -> derive.Decision:
    lane = "in_session" if kind == "actions_only_high" else "actions"
    claims = {
        "C1": {"lane": "x", "severity": "High"},
        "C2": {"lane": lane, "severity": "Low" if grouping.endswith("nit") else "High"},
    }
    groups = [["C1", "C2"]] if grouping != "none" else []
    judged = {"C1": {**JUDGED_ROWS[mark], "cause": "test_gap", **(judged_extra or {})}}
    item = {"kind": kind, "subject": "S", "status": "judge", "decisive": ["C1"], "collision": False}
    return derive.decide(item, claims, judged, groups, CR)


@pytest.mark.parametrize(("kind", "grouping"), sorted(EXPECTED))
def test_decide_table(kind: str, grouping: str) -> None:
    for mark, cell in zip(MARK_ORDER, EXPECTED[(kind, grouping)].split(), strict=True):
        want_lane, want_cause = cell.split("/")
        got = _decide(kind, grouping, mark)
        assert (got.erring_lane, got.cause_class) == (want_lane, "test_gap" if want_cause == "J" else want_cause), (
            kind,
            grouping,
            mark,
        )
    assert _decide(kind, grouping, "cannot").reason == "cannot_determine"


def test_cells_key_set_is_complete() -> None:
    kinds = {"actions_only_high": ["none", "in_session_blocking", "in_session_nit"], "under_graded": ["none"]}
    kinds |= {k: ["none", "actions_blocking", "actions_nit"] for k in ("break", "divergent_high")}
    want = {(k, g, m) for k, groupings in kinds.items() for g in groupings for m in derive.MARKS}
    assert set(derive.CELLS) == want


def test_cannot_guard_precedes_grouping() -> None:
    got = _decide("break", "actions_blocking", "cannot")
    assert got.reason == "cannot_determine" and got.erring_lane is None


def test_aggregation_precedence() -> None:
    def run(marks: dict[str, str], groups: list[list[str]] | None = None) -> derive.Decision:
        claims = {c: {"lane": "in_session", "severity": "High"} for c in marks} | {
            "A": {"lane": "actions", "severity": "High"}
        }
        judged = {c: {**JUDGED_ROWS[m], "cause": "test_gap"} for c, m in marks.items()}
        item = {"kind": "break", "subject": "verdict", "status": "judge", "decisive": list(marks), "collision": False}
        return derive.decide(item, claims, judged, groups or [], CR)

    assert run({"C1": "not", "C2": "holds_blocking"}).erring_lane == "actions_miss"
    assert run({"C1": "not", "C2": "either"}).erring_lane == "both_defensible"
    assert run({"C1": "not", "C2": "holds_nit"}).erring_lane == "in_session_false_alarm"
    assert run({"C1": "not", "C2": "holds_blocking"}).cause_claim == "C2"
    mismatch = run({"C1": "holds_blocking", "C2": "holds_blocking"}, [["C1", "A"], ["C2", "A"]])
    assert (mismatch.erring_lane, mismatch.cause_class) == ("subject_mismatch", "wrong_anchor")
    mixed = run({"C1": "holds_blocking", "C2": "not"}, [["C1", "A"]])
    assert mixed.erring_lane == "in_session_false_alarm"


def test_cause_override_spares_severity_cells() -> None:
    outside = _decide("break", "none", "holds_blocking", {"needs_outside_repo": True})
    assert outside.cause_class == "out_of_reach"
    spared = _decide("break", "actions_nit", "holds_blocking", {"needs_outside_repo": True})
    assert (spared.erring_lane, spared.cause_class) == ("actions_miss", "severity_grading")
    other = _decide("break", "none", "not", {"needs_outside_repo": True})
    assert other.erring_lane == "in_session_false_alarm"


def test_input_asymmetry_only_where_the_row_lists_it() -> None:
    claims = {"C1": {"lane": "x", "severity": "blocking"}}
    judged = {"C1": {"holds": "holds", "severity": "blocking", "cause": "test_gap", "needs_outside_repo": True}}
    item = {"kind": "break", "subject": "verdict", "status": "judge", "decisive": ["C1"], "collision": False}
    assert derive.decide(item, claims, judged, [], PC).cause_class == "input_asymmetry"
    judged["C1"]["severity"] = "High"
    cr_item = derive.decide(item, {"C1": {"lane": "x", "severity": "High"}}, judged, [], CR)
    assert cr_item.cause_class == "out_of_reach"


def test_unhandled_kind_reads_undecided() -> None:
    got = derive.decide({"kind": "unstable", "subject": "verdict", "status": "judge", "decisive": []}, {}, {}, [], CR)
    assert got.reason == "unhandled_kind"
    fetch = fetch_of([break_pr()], [item(kind="unstable")])
    assert statuses(fetch) == ["unhandled_kind"]


def test_masked_or_colliding_subjects_get_no_record() -> None:
    fetch = fetch_of([break_pr()], [item(subject="[redacted]"), item(subject="S"), item(subject="S")])
    assert statuses(fetch) == ["masked_subject", "name_collision", "name_collision"]
    for it in fetch["items"]:
        assert derive.decide({**it, "decisive": []}, {}, {}, [], CR).reason == it["status"]


def _stage(tmp_path: Path, gate_result: str | None = "PASS", sketch: str = "assert the guard") -> tuple[Path, Path]:
    prs = [break_pr(1, H1), break_pr(2, H2)]
    prs[1].state = "open"
    fetch = fetch_of(
        prs,
        [item(), item(change="2", sha=H2), item(change="3", sha=H3), item(subject="[redacted]"), item("break", "OLD")],
        recorded={records.record_name(H1, "OLD")},
        excludes={H3[:12]},
    )
    raw = packets.assign_tokens(fetch, "s")
    work = tmp_path / "pass"
    key = packets.write_packets(fetch, {t: f"plain {t}" for t in raw}, "s", work)
    root = tmp_path / "repo"
    (root / "docs/contracts").mkdir(parents=True)
    shutil.copy(ROOT / registration.PATH, root / registration.PATH)
    claims = {}
    for input_id, box in key["inputs"].items():
        claims = {
            cid: {
                "holds": "holds",
                "severity": "High",
                "cause": "test_gap",
                "deterministic_candidate": True,
                "check_sketch": sketch,
            }
            for cid in box["claims"]
        }
        (work / "judgements" / "code_reviewer").mkdir(parents=True, exist_ok=True)
        (work / "judgements" / "code_reviewer" / f"{input_id}.json").write_text(
            json.dumps({"input": input_id, "rubric": gate.RUBRIC, "claims": claims, "groups": []})
        )
    heads = [{"head_sha": H1, "actions_run_ref": ACT_REF, "in_session_run_ref": IN_REF}]
    (work / "readback-code_reviewer.json").write_text(
        json.dumps({"registration_sha256": REG_SHA, "prs": [{"change_id": "1", "heads": heads}], "undisposed": fetch["items"]})
    )
    if gate_result:
        doc = {"result": gate_result, "rubric": gate.RUBRIC, "demoted": [], "stats": {}, "digest": gate.digest(work)}
        (work / "gate.json").write_text(json.dumps(doc))
    return work, root


def test_records_refuse_without_a_passing_gate(tmp_path: Path) -> None:
    work, root = _stage(tmp_path, gate_result="FAIL")
    with pytest.raises(ValueError, match="gate_not_passed"):
        derive.write_records(work, "code_reviewer", root)
    assert not (root / "audits").exists()
    assert cli.main(["records", "--dir", str(work)]) == 1


def test_records_validate_against_row_vocabularies(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    names = derive.write_records(work, "code_reviewer", root, date(2026, 12, 4))
    assert names == [records.record_name(H1, "verdict")]
    doc = yaml.safe_load((root / "audits/dual-run/code_reviewer" / names[0]).read_text())
    rec = records.Record.model_validate(doc)
    assert records.in_vocabulary(rec, records.vocabularies(CR.disposition))
    assert rec.in_session_run_ref == IN_REF and rec.actions_run_ref == ACT_REF and rec.deterministic_candidate is True
    with pytest.raises(ValueError, match="record_exists"):
        derive.write_records(work, "code_reviewer", root)


def test_records_pragma_only_hash_and_ref_lines(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    (name,) = derive.write_records(work, "code_reviewer", root, date(2026, 12, 4))
    text = (root / "audits/dual-run/code_reviewer" / name).read_text()
    marked = {ln.split(":", 1)[0] for ln in text.splitlines() if ln.endswith("# pragma: allowlist secret")}
    assert marked == {"head_sha", "in_session_run_ref", "registration_sha256"}
    rec = records.Record.model_validate(yaml.safe_load(text))
    assert rec.head_sha == H1 and rec.in_session_run_ref == IN_REF and rec.actions_run_ref == ACT_REF
    assert yaml.safe_load(text)["registration_sha256"] == REG_SHA
    assert "pragma" not in "".join(
        ln for ln in text.splitlines() if ln.split(":", 1)[0] in ("subject", "check_sketch", "change_id")
    )


def test_registration_sha_comes_from_the_readback(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    (name,) = derive.write_records(work, "code_reviewer", root)
    assert yaml.safe_load((root / "audits/dual-run/code_reviewer" / name).read_text())["registration_sha256"] == REG_SHA
    other, root2 = _stage(tmp_path / "two")
    readback = json.loads((other / "readback-code_reviewer.json").read_text())
    del readback["registration_sha256"]
    (other / "readback-code_reviewer.json").write_text(json.dumps(readback))
    with pytest.raises(ValueError, match="readback_lacks_registration"):
        derive.write_records(other, "code_reviewer", root2)


def test_no_record_for_open_excluded_recorded_or_undecided_items(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    derive.write_records(work, "code_reviewer", root)
    written = sorted(p.name for p in (root / "audits/dual-run/code_reviewer").glob("*.yaml"))
    assert written == [records.record_name(H1, "verdict")]
    out = derive.coverage(work, "code_reviewer", work / "readback-code_reviewer.json", root, 1)
    assert out["counts"] == {"recorded": 1, "open": 1, "excluded": 1, "undecided masked_subject": 1, "already_recorded": 1}
    assert out["unaccounted"] == 0 and out["new_files"] == 1


def test_check_sketch_refuses_title_text(tmp_path: Path) -> None:
    work, root = _stage(tmp_path, sketch="this check repeats plain t1 plain t2 plain t3 plain t4 plain t5 plain t6")
    key = json.loads((work / "key-code_reviewer.json").read_text())
    box = next(iter(key["inputs"].values()))
    assert derive.shares_run("a b c d e f g", "x a b c d e f y") and not derive.shares_run("a b c d e", "a b c d e")
    box["claims"] = {
        cid: {**c, "raw_title": "this check repeats plain t1 plain t2 plain t3 plain t4"} for cid, c in box["claims"].items()
    }
    (work / "key-code_reviewer.json").write_text(json.dumps(key))
    (work / "gate.json").write_text(json.dumps({**json.loads((work / "gate.json").read_text()), "digest": gate.digest(work)}))
    with pytest.raises(ValueError, match="sketch_shares_title"):
        derive.write_records(work, "code_reviewer", root)


def test_dir_inside_checkout_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["tells", "--dir", str(ROOT / "docs")]) == 2
    assert "dir_inside_checkout" in capsys.readouterr().err
    link = tmp_path / "link"
    link.symlink_to(ROOT / "docs")
    assert cli.main(["tells", "--dir", str(link)]) == 2
    assert cli.main(["tells", "--dir", str(tmp_path)]) == 0
    assert "tells 0" in capsys.readouterr().out


def test_committed_records_parse() -> None:
    for persona in ("plan_critic", "code_reviewer"):
        vocab = records.vocabularies(registration.parse_row(REG_TEXT, persona).disposition)
        for path in (ROOT / "audits/dual-run" / persona).glob("*.yaml"):
            rec = records.Record.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
            assert rec.persona == persona and records.in_vocabulary(rec, vocab)
            assert path.name == records.record_name(rec.head_sha, rec.subject)


def test_fetch_retries_a_dropped_connection_then_fails_typed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.personas.dual_run import __main__ as tool

    calls: list[int] = []

    def drop(*_a: Any, **_k: Any) -> Any:
        calls.append(1)
        raise ConnectionError("dropped")

    monkeypatch.setattr(tool, "window_facts", drop)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    readback = tmp_path / "rb.json"
    readback.write_text(
        json.dumps({"registration_sha256": REG_SHA, "window": {"day_from": "a", "day_to": "b"}, "undisposed": []})
    )
    with pytest.raises(packets.PacketError, match="network_unavailable"):
        packets.fetch_phase(tmp_path, "code_reviewer", readback, set(), "s", None)
    assert len(calls) == 4


def test_cli_write_phase_reads_titles_by_persona_and_refuses_gaps(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fetch = fetch_of([break_pr()], [item()])
    raw = packets.assign_tokens(fetch, "s")
    (tmp_path / "fetch-code_reviewer.json").write_text(json.dumps(fetch))
    (tmp_path / "titles.json").write_text(json.dumps({"plan_critic": {}, "code_reviewer": dict.fromkeys(raw, "plain")}))
    args = ["packets", "--dir", str(tmp_path), "--persona", "code_reviewer", "--phase", "write", "--seed", "s"]
    assert cli.main(args) == 0 and (tmp_path / "key-code_reviewer.json").exists()
    (tmp_path / "key-code_reviewer.json").unlink()
    (tmp_path / "titles.json").write_text(json.dumps({"code_reviewer": {}}))
    assert cli.main(args) == 1
    assert "missing_normalised_title" in capsys.readouterr().err and not (tmp_path / "key-code_reviewer.json").exists()


def test_retrying_fetch_row_retries_then_reports_a_failed_row(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    seen: list[int] = []

    def flaky(*_a: Any) -> Any:
        seen.append(1)
        if len(seen) < 3:
            raise OSError("proxy")
        return "text", {"ok": 1}

    failures: list[str] = []
    assert packets._retrying_fetch_row(flaky, failures)(None, "s1", "p", "e", 1) == ("text", {"ok": 1}) and failures == []

    def dead(*_a: Any) -> Any:
        raise OSError("proxy")

    assert packets._retrying_fetch_row(dead, failures)(None, "s2", "p", "e", 1) == ("", {}) and failures == ["s2"]


def test_in_session_title_skips_json_lines_and_matches_on_boundaries() -> None:
    text = "\n".join(
        [
            '{"id": "x.py:1:a", "title": "json junk"}',
            'PERSONA_RESULT: {"findings": [{"id": "x.py:1:a"}, {"id": "x.py:1:ab"}]}',
            "- x.py:1:ab -- the longer id's line",
            "- x.py:1-4 the prefix line for the shorter id",
        ]
    )
    assert packets.title_from_text(text, "x.py:1:ab", "in_session") == "the longer id's line"
    assert packets.title_from_text(text, "x.py:1:a", "in_session") is None
    assert packets.title_from_text('{"id": "q"}', "q", "in_session") is None


def test_in_session_reads_are_cached_per_day_and_skip_failed_days(tmp_path: Path) -> None:
    calls: list[str] = []
    failures: list[str] = []

    def original(_n: Any, _c: Any, day: str, _to: str) -> Any:
        calls.append(day)
        if day == "2026-12-02":
            failures.append("s")
        return [f"row-{day}"], {f"run-{day}": "fp"}

    read = packets._cached_in_session(original, tmp_path, failures)
    rows, subjects = read(None, None, "2026-12-01", "2026-12-02")
    assert rows == ["row-2026-12-01", "row-2026-12-02"] and set(subjects) == {"run-2026-12-01", "run-2026-12-02"}
    assert sorted(p.name for p in tmp_path.glob("*.pkl")) == ["insession-2026-12-01.pkl"]
    read(None, None, "2026-12-01", "2026-12-02")
    assert calls == ["2026-12-01", "2026-12-02", "2026-12-02"]


def test_title_reader_takes_claim_text_after_a_marker_line() -> None:
    text = (
        '1. **PC2-5b:shard-obligations** (blocking, mechanical: validate_x; anchor `context` "Kept shards")\n'
        "   - **Defect:** round 1 added a file to scope but did not name the graduated shards.\n"
        "   - **Also:** something else.\n"
    )
    title = packets.title_from_text(text, "PC2-5b:shard-obligations", "in_session")
    assert title == "round 1 added a file to scope but did not name the graduated shards."
    plain = "1. **PC2-6:x** (nit, judgement; anchor `scope[a.py]`) The retry loop hides the final failure.\n"
    assert (
        packets.title_from_text(plain, "PC2-6:x", "in_session")
        == "(nit, judgement; anchor `scope[a.py]`) The retry loop hides the final failure."
    )
    bare = "1. **PC2-7:y** (nit, mechanical)\n\n2. **PC2-8:z** (nit)\n"
    assert packets.title_from_text(bare, "PC2-7:y", "in_session") is None
    crit = "1. **PC2-7:y** (nit, mechanical)\n   Fixed earlier (DDP3-01) in the plan.\n"
    assert packets.title_from_text(crit, "PC2-7:y", "in_session") is None
    cross = "See PC2-9:q above.\n1. **PC2-9:q** (nit) The guard misses the empty case.\n"
    assert packets.title_from_text(cross, "PC2-9:q", "in_session") == "(nit) The guard misses the empty case."
    still = "1. **PC2-4:w** (nit)\n   (nit, mechanical: `x_y`)\n"
    assert packets.title_from_text(still, "PC2-4:w", "in_session") is None
    colon = '1. **XX3-01** (nit) The guard misses the empty case.\nPERSONA_RESULT: {"findings": [{"id": "XX3-01:scope[a]"}]}\n'
    assert packets.title_from_text(colon, "XX3-01:scope[a]", "in_session") == "(nit) The guard misses the empty case."
    short = "- PC2-3:v Add test_x\n"
    assert packets.title_from_text(short, "PC2-3:v", "in_session") == "Add test_x"


def test_decisive_sample_is_seeded_and_decisive_only(tmp_path: Path) -> None:
    items = [{"status": "judge", "input": "in1", "decisive": [f"C{n}"]} for n in range(1, 9)]
    items += [{"status": "open", "input": "in1", "decisive": ["C99"]}, {"status": "judge", "input": "in2", "decisive": []}]
    for persona in ("plan_critic", "code_reviewer"):
        (tmp_path / f"key-{persona}.json").write_text(json.dumps({"persona": persona, "inputs": {}, "items": items}))
    got = screen.sample_decisive(tmp_path, 5, "s")
    assert len(got) == 5 and all(e["claim_id"] != "C99" for e in got)
    assert screen.sample_decisive(tmp_path, 5, "s") == got != screen.sample_decisive(tmp_path, 5, "other")
    assert json.loads((tmp_path / "repeat-sample.json").read_text()) == screen.sample_decisive(tmp_path, 5, "other")


def _fake_cov(monkeypatch: pytest.MonkeyPatch, persona: str, specs: list[tuple[str, str, str | None]], extra: int = 0):
    """coverage over crafted items (kind, status, undecided reason); extra pads the read-back with excluded items."""
    listed, triples = [], []
    for n, (kind, status, reason) in enumerate(specs):
        entry = {"change_id": str(n), "head_sha": f"h{n}", "subject": f"s{n}", "kind": kind}
        listed.append(entry)
        item = {**entry, "status": status, "name": f"n{n}"}
        triples.append((item, SimpleNamespace(reason=reason) if reason else None, None))
    for n in range(extra):
        entry = {"change_id": f"x{n}", "head_sha": f"x{n}", "subject": "s", "kind": "break"}
        listed.append(entry)
        triples.append(({**entry, "status": "excluded", "name": "x"}, None, None))
    monkeypatch.setattr(derive, "decisions", lambda *_a: triples)
    monkeypatch.setattr(derive, "read_json", lambda _p: {"undisposed": listed})
    monkeypatch.setattr(derive, "require_gate", lambda *_a: {})
    return lambda planned=True: derive.coverage(Path("."), persona, Path("rb.json"), Path("."), 0, planned=planned)


def test_coverage_exits_1_on_a_bound_breach(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work, root = _stage(tmp_path)
    readback = work / "readback-code_reviewer.json"
    planned = derive.coverage(work, "code_reviewer", readback, root, 0, planned=True)
    assert planned["counts"]["would-record"] == 1 and planned["breach"] == [] and planned["limit"] == 3
    monkeypatch.setattr(cli, "paths", SimpleNamespace(current=lambda: SimpleNamespace(project_root=root)))
    monkeypatch.setattr(cli, "_new_files", lambda *_a: 0)
    args = ["coverage", "--dir", str(work), "--persona", "code_reviewer", "--readback", str(readback)]
    assert cli.main([*args, "--planned"]) == 0
    (work / "gate.json").write_text(json.dumps({"result": "FAIL"}))
    assert cli.main([*args, "--planned"]) == 1 and derive.coverage(work, "code_reviewer", readback, root, 0)["breach"]
    monkeypatch.undo()


def test_coverage_bounds_per_persona(monkeypatch: pytest.MonkeyPatch) -> None:
    unchecked = ("actions_only_high", "undecided", "cannot_determine")
    run = _fake_cov(monkeypatch, "code_reviewer", [unchecked] * 3, extra=4)
    assert run()["breach"] == [] and run()["limit"] == 3 and run()["other"] == 0
    run = _fake_cov(monkeypatch, "code_reviewer", [unchecked] * 4, extra=3)
    assert run()["breach"] == ["bound"]
    run = _fake_cov(monkeypatch, "code_reviewer", [unchecked, ("break", "undecided", "no_decisive_claim")], extra=5)
    assert run()["breach"] == [] and run()["other"] == 1
    run = _fake_cov(
        monkeypatch,
        "code_reviewer",
        [unchecked, ("break", "undecided", "no_decisive_claim"), ("divergent_high", "open", None)],
        extra=4,
    )
    assert run()["breach"] == ["bound"] and run()["other"] == 2
    run = _fake_cov(monkeypatch, "plan_critic", [("break", "open", None)] * 2, extra=6)
    assert run()["limit"] == 2 and run()["breach"] == []
    run = _fake_cov(monkeypatch, "plan_critic", [("break", "open", None)] * 3, extra=5)
    assert run()["breach"] == ["bound"]
    with pytest.raises(derive.NoLimit):
        derive.coverage(Path("."), "scout", Path("rb.json"), Path("."), 0, planned=True)


def test_cli_exits_2_for_a_persona_with_no_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: object) -> None:
        raise derive.NoLimit("no_limit_entry")

    monkeypatch.setattr(cli, "paths", SimpleNamespace(current=lambda: SimpleNamespace(project_root=tmp_path / "repo")))
    monkeypatch.setattr(cli.d, "coverage", refuse)
    monkeypatch.setattr(cli, "_new_files", lambda *_a: 0)
    args = ["coverage", "--dir", str(tmp_path / "pass"), "--persona", "plan_critic", "--readback", "rb.json"]
    assert cli.main(args) == 2


def test_report_headline_splits_in_session_blocks(tmp_path: Path) -> None:
    work, root = _stage(tmp_path)
    rows = report.headline(work, "code_reviewer", root)
    assert list(rows)[0] == "break" and sum(rows["break"].values()) == 5
    assert rows["break"]["open"] == 1 and rows["break"]["actions_miss"] == 1
    assert rows["break"]["excluded"] == 1 and rows["break"]["already_recorded"] == 1
    text = report.report(work, root)
    assert "single blind judge" in text and "no human gate" in text and "## Repeat diagnostic" in text
    assert report.UNCHECKED_LABEL == "unchecked: evidence outside the repository"
    assert "bound: code_reviewer 3 items, at most 1 other than an unchecked actions_only_high" in text


def _result(*ids: str) -> str:
    return "PERSONA_RESULT: " + json.dumps({"findings": [{"id": i} for i in ids]}) + "\n"


def test_title_reader_lookup_prefix_rules() -> None:
    body = "1. **XX3-01** (nit) The guard misses the empty case.\n"
    ok = body + _result("XX3-01:scope[a]")
    assert packets.title_from_text(ok, "XX3-01:scope[a]", "in_session") == "(nit) The guard misses the empty case."
    assert packets.title_from_text(body, "XX3-01:scope[a]", "in_session") is None
    shared = body + _result("XX3-01:scope[a]", "XX3-01:scope[b]")
    assert packets.title_from_text(shared, "XX3-01:scope[a]", "in_session") is None
    outside = "see XX3-01 for the guard that misses the empty case\n" + _result("XX3-01:scope[a]")
    assert packets.title_from_text(outside, "XX3-01:scope[a]", "in_session") is None
    inside = "- XX3-010 (nit) A different finding about retries.\n" + _result("XX3-01:scope[a]")
    assert packets.title_from_text(inside, "XX3-01:scope[a]", "in_session") is None
    full = "- XX3-01:scope[a] (nit) The full id wins here.\n" + body + _result("XX3-01:scope[a]")
    assert packets.title_from_text(full, "XX3-01:scope[a]", "in_session") == "(nit) The full id wins here."
    marker = "1. **XX3-01** (nit, mechanical)\n   - **Defect:** the guard misses the empty case.\n" + _result(
        "XX3-01:scope[a]"
    )
    assert packets.title_from_text(marker, "XX3-01:scope[a]", "in_session") == "the guard misses the empty case."
    stopped = "1. **XX3-01** (nit)\n2. **XX3-02** (nit) Another finding.\n" + _result("XX3-01:scope[a]", "XX3-02:scope[b]")
    assert packets.title_from_text(stopped, "XX3-01:scope[a]", "in_session") is None


def test_redacted_anchor_is_unknown_in_the_normaliser_input() -> None:
    ins = rev("i1", "REVISE", [fnd("I1", file="bad anchor!", line=1), fnd("I2", file="c.py", line=5)])
    act = rev("litellm:gha:1/1", "PROCEED", [fnd("A1", file="ok.py", line=2)])
    fetch = fetch_of([pr(1, [head(H1, 100.0, [ins], [act])])], [item()])
    raw = packets.assign_tokens(fetch, "s")
    assert "unknown" in {v["anchor"] for v in raw.values()} and "[redacted]" not in json.dumps(raw)


def test_tells_reads_lookup_ids_as_whole_tokens(tmp_path: Path) -> None:
    def key_with(finding_id: str) -> None:
        key = json.loads((tmp_path / "key-code_reviewer.json").read_text())
        key["inputs"]["in1"]["claims"]["C1"]["refs"] = [["litellm:x", finding_id]]
        (tmp_path / "key-code_reviewer.json").write_text(json.dumps(key))

    _cards(tmp_path, gloss="commit 9ab12f3 and ab12-x_y were touched")
    key_with("ab12:scope[a]")
    assert not any("finding_id" in h for h in screen.tells(tmp_path))
    shutil.rmtree(tmp_path / "cards")
    _cards(tmp_path, gloss="the ab12 row misses a guard")
    key_with("ab12:scope[a]")
    assert any("finding_id" in h for h in screen.tells(tmp_path))
