"""The dual-run tool's plan-PR mode (rec-5760): decision_scout rows, subject keys, carried and stale heads, per-row resets."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import count, pairing, plan_pairing, records, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review, in_set, matches, plan_row
from scripts.personas.dual_run.judge import judge as judge_fn
from scripts.roadmap import plan_fingerprint

ROOT = Path(__file__).resolve().parents[2]
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
PERSONA = "decision_scout"
SCOUT = registration.parse_row(REG_TEXT, PERSONA)
CODE = registration.parse_row(REG_TEXT, "code_reviewer")
COUNTING = SCOUT.model_copy(update={"status": "counting", "n": 20, "seed_key_sha256": "a" * 64})
VALID = ("BLOCK", "NO_FLAGS", "FLAGS_FOUND")
PLAN_PATH = "docs/plans/PLAN-decision-scout-dual-run.yaml"
BASE = "b" * 40
START = 100.0
TREE = plan_fingerprint.load_tree(ROOT)
REAL_PLAN = yaml.safe_load((ROOT / PLAN_PATH).read_text(encoding="utf-8"))
REAL_FP = plan_fingerprint.fingerprint(plan_fingerprint.projection(REAL_PLAN, TREE))
OTHER_FP = "v1:" + "0" * 64


def plan_text(fp: str | None, gate: str = "decision-scout") -> str:
    doc = dict(REAL_PLAN)
    doc["gate_rounds"] = [{"gate": gate, "round": 1, "verdict": "NO_FLAGS", "scout_input_fingerprint": fp}] if fp else []
    return yaml.safe_dump(doc)


def show_for(by_head: dict[str, str]) -> Any:
    def show(rev: str, path: str) -> str | None:
        return by_head.get(rev) if path == PLAN_PATH else None

    return show


def fnd(severity: str = "BLOCK", kind: str = "contradiction", anchor: str = "dec:229") -> Finding:
    return Finding("", None, severity, f"{kind}:{anchor}", kind, anchor)


def rev(ref: str, verdict: str, findings: tuple[Finding, ...] = (), **over: Any) -> Review:
    fields: dict[str, Any] = {
        "definition_sha256": "d" * 64,
        "served_model": "m",
        "dirty": None,
        "parsed": True,
        "valid_verdicts": VALID,
    }
    fields.update(over)
    return Review(run_ref=ref, verdict=verdict, findings=findings, **fields)


def head(sha: str, at: float, act: list[Review] | None = None, ins: list[Review] | None = None, **over: Any) -> HeadFacts:
    over.setdefault("actions_created_at", at + 1)
    over.setdefault("base_sha", BASE)
    return HeadFacts(sha=sha, committed_at=at, in_session=ins or [], actions=act or [], **over)


def plan_pr(number: int, heads: list[HeadFacts], paths: tuple[str, ...] = (PLAN_PATH,), **over: Any) -> PrFacts:
    fields: dict[str, Any] = {
        "branch": "claude/x",
        "state": "closed",
        "merged_at": heads[-1].committed_at + 50,
        "closed_at": heads[-1].committed_at + 50,
        "changed_paths": paths,
    }
    fields.update(over)
    return PrFacts(number=number, heads=heads, **fields)


def ctx(row: Any = COUNTING, advisory: str = "enabled") -> pairing.Context:
    return pairing.Context(row, ("agent/", "claude/", "ccr-"), lambda _t: advisory)


def prepared(
    facts: PrFacts,
    fps: dict[str, str | None],
    rounds: dict[str, list[Review]],
    carried: dict[str, str] | None = None,
    row: Any = COUNTING,
) -> PrFacts:
    texts = {sha: plan_text(fp) for sha, fp in fps.items()}
    by_head = {
        sha: [dataclasses.replace(r, dirty=False) for r in rounds.get(fp, [])] for sha, fp in fps.items() if fp is not None
    }
    plan_pairing.enrich(facts, row, PERSONA, show_for(texts), lambda _b: TREE, by_head, carried)
    return facts


def window(prs: list[PrFacts], row: Any = COUNTING) -> count.Reads:
    outcomes = tool.pair_window(prs, ctx(row))
    return count.count_window(outcomes, row, START if row.status == "counting" else None, [], 10_000.0)


def agree_pr(number: int, at: float, fp: str = REAL_FP) -> PrFacts:
    facts = plan_pr(number, [head(f"h{number}", at, [rev(f"litellm:gha:{number}/1/r", "NO_FLAGS")])])
    return prepared(facts, {f"h{number}": fp}, {fp: [rev(f"is{number}", "NO_FLAGS")]})


def test_a_plan_pr_pairs_the_actions_run_with_the_gate_row_round_of_the_same_input() -> None:
    facts = agree_pr(1, 200.0)
    results = pairing.pair_pr(facts, ctx())
    assert [r.outcome for r in results] == ["agree"] and results[0].in_session_run_ref == "is1"
    assert results[0].subject_key == REAL_FP
    stray = plan_pr(2, [head("h2", 300.0, [rev("litellm:gha:2/1/r", "NO_FLAGS")])])
    prepared(stray, {"h2": REAL_FP}, {OTHER_FP: [rev("is9", "NO_FLAGS")]})
    assert pairing.pair_pr(stray, ctx())[0].skip_reason == "no_pair"


def test_a_head_whose_recomputed_fingerprint_differs_from_its_gate_row_is_stale_scout() -> None:
    cited = int(REAL_PLAN["cites"][0].removeprefix("dec:").split("#")[0])
    moved = dataclasses.replace(TREE, decision_hashes={**TREE.decision_hashes, cited: "moved"})
    facts = plan_pr(1, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])])
    texts = {"h1": plan_text(REAL_FP)}
    rounds = {"h1": [rev("is1", "NO_FLAGS", dirty=False)]}
    plan_pairing.enrich(facts, COUNTING, PERSONA, show_for(texts), lambda sha: TREE if sha == BASE else moved, rounds)
    assert pairing.pair_pr(facts, ctx())[0].skip_reason == "stale_scout"
    lost = plan_pr(4, [head("h4", 500.0, [rev("litellm:gha:4/1/r", "NO_FLAGS")])])
    plan_pairing.enrich(
        lost, COUNTING, PERSONA, show_for({"h4": plan_text(REAL_FP)}), lambda sha: TREE if sha == BASE else None, {}
    )
    assert pairing.pair_pr(lost, ctx())[0].skip_reason == "stale_scout"
    ok = agree_pr(2, 300.0)
    got = window([facts, ok])
    assert got.ceilings["unpaired_share"] == 0.0 and got.prs[0].mark == "skipped"
    unreadable = plan_pr(3, [head("h3", 400.0, [rev("litellm:gha:3/1/r", "NO_FLAGS")], base_sha=None)])
    prepared(unreadable, {"h3": REAL_FP}, {REAL_FP: [rev("is3", "NO_FLAGS")]})
    assert pairing.pair_pr(unreadable, ctx())[0].skip_reason == "stale_scout"


def test_a_scout_round_pairs_with_the_actions_run_on_the_clean_head_it_judged() -> None:
    h1 = head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])
    h2 = head("h2", 300.0, [rev("litellm:gha:2/1/r", "NO_FLAGS")])
    facts = plan_pr(1, [h1, h2])
    texts = {"h1": plan_text(None), "h2": plan_text(None)}
    rounds = {"h1": [rev("is1", "NO_FLAGS", dirty=False)]}
    plan_pairing.enrich(facts, COUNTING, PERSONA, show_for(texts), lambda _b: TREE, rounds)
    first, second = facts.heads
    assert first.subject_key == REAL_FP and [r.run_ref for r in first.in_session] == ["is1"]
    assert second.in_session == [] and second.subject_key == REAL_FP
    results = pairing.pair_pr(facts, ctx())
    assert results[0].outcome == "agree" and results[0].in_session_run_ref == "is1"


def test_a_dirty_or_unattributed_scout_round_reads_no_pair() -> None:
    def outcome(dirty: bool | None) -> Any:
        facts = plan_pr(1, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])])
        plan_pairing.enrich(
            facts,
            COUNTING,
            PERSONA,
            show_for({"h1": plan_text(None)}),
            lambda _b: TREE,
            {"h1": [rev("is1", "NO_FLAGS", dirty=dirty)]},
        )
        return pairing.pair_pr(facts, ctx())[0]

    assert outcome(False).outcome == "agree"
    assert outcome(True).skip_reason == "no_pair"
    assert outcome(None).skip_reason == "no_pair"


def test_window_facts_keys_scout_rounds_by_the_judged_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.persona_contracts import findings_read
    from scripts.persona_contracts.findings import FindingRow
    from scripts.telemetry_capture import read_route

    base: dict[str, Any] = {
        "tenant_id": None, "project_id": None, "agent_run_id": "run-1", "finding_ordinal": 0, "agent_type": "decision-scout",
        "definition_sha256": "d" * 64, "lane": "in_session", "kind": "verdict", "verdict": "NO_FLAGS", "finding_id": None,
        "severity": None, "origin": None, "anchor": None, "subject_sha": "h1", "subject_dirty": False,
        "parse_status": "parsed", "projection_version": 3, "source_event_id": None, "run_ref": "is-run-1",
        "run_outcome": "verdict", "failure_id": None, "served_model": "m",
    }  # fmt: skip
    rows = [FindingRow(**base)]
    seen: dict[str, Any] = {}

    def spy(get: Any, repo: str, number: int, actions: Any, in_session: Any, index: Any, pr: Any, *rest: Any) -> PrFacts:
        return plan_pr(number, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])])

    def spy_enrich(facts: Any, row: Any, persona: str, show_at: Any, trees: Any, rounds: Any, *rest: Any) -> None:
        seen["rounds"] = rounds

    reg = registration.Registration(PERSONA, SCOUT, "0" * 64, ())
    pr_doc = {"created_at": "2026-11-28T08:00:00Z", "merged_at": "2026-11-28T12:00:00Z", "closed_at": "2026-11-28T12:00:00Z"}
    monkeypatch.setattr(tool, "make_git", lambda root: None)
    monkeypatch.setattr(tool.registration, "load_registration", lambda git, persona: reg)
    monkeypatch.setattr(tool, "window_pr_numbers", lambda *a: ([7], {7: 1.0}, {}, {}))
    monkeypatch.setattr(tool, "_single", lambda get, path: pr_doc)
    monkeypatch.setattr(tool, "_list", lambda get, path: [{"filename": "docs/plans/PLAN-x.yaml"}])
    monkeypatch.setattr(tool, "earliest_run", lambda *a: None)
    monkeypatch.setattr(tool, "read_day", lambda: "2026-11-30")
    monkeypatch.setattr(tool, "pr_facts", spy)
    monkeypatch.setattr(tool, "_show_at", lambda git, repo: lambda rev, path: None)
    monkeypatch.setattr(tool.pairing, "branch_prefixes", lambda git: ("claude/",))
    monkeypatch.setattr(tool.pairing, "advisory_reader", lambda git, persona: lambda _t: "enabled")
    monkeypatch.setattr(tool.count, "main_resets", lambda git, persona, *r: [])
    monkeypatch.setattr(tool, "tree_hash", lambda *a: None)
    monkeypatch.setattr(tool, "read_back", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(plan_pairing, "enrich", spy_enrich)
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda root: 1)
    monkeypatch.setattr(findings_read, "read_actions", lambda *a: ([], []))
    monkeypatch.setattr(findings_read, "read_in_session_subjects", lambda *a: (rows, {"run-1": REAL_FP}))
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: type("R", (), {"named": None})())
    monkeypatch.setattr(read_route, "content_reader", lambda profile: None)
    assert tool.run(PERSONA, "2026-11-28", "2026-11-28", None) == {"ok": True}
    assert list(seen["rounds"]) == ["h1"] and [r.run_ref for r in seen["rounds"]["h1"]] == ["is-run-1"]


def test_the_scout_row_and_roadmap_state_the_judged_commit_pair() -> None:
    assert SCOUT.status == "calibrating" and SCOUT.n is None
    assert "judged that same head" in SCOUT.pairing
    assert "main" in SCOUT.skip_reason_meaning["stale_scout"] and "moved" in SCOUT.skip_reason_meaning["stale_scout"]
    roadmap = (ROOT / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8")
    assert "[Amendment 2026-12-18, PLAN-scout-pairing-judged-head" in roadmap


def test_a_carried_verdict_is_judged_once_at_its_origin() -> None:
    origin = head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])
    later = head("h2", 300.0)
    facts = plan_pr(1, [origin, later])
    prepared(facts, {"h1": REAL_FP, "h2": REAL_FP}, {REAL_FP: [rev("is1", "NO_FLAGS")]}, carried={"h2": "h1"})
    results = pairing.pair_pr(facts, ctx())
    assert [(r.head_sha, r.skip_reason or r.outcome) for r in results] == [("h1", "agree"), ("h2", "carried")]
    assert results[1].detail["carried_from"] == "h1"
    got = window([facts])
    assert got.prs[0].mark == "counted" and got.ceilings["no_verdict_share"] == 0.0 and got.ceilings["unpaired_share"] == 0.0


def test_scout_findings_match_by_target_across_contradictions_and_spirit() -> None:
    block = fnd("BLOCK", "contradiction", "dec:229")
    spirit = fnd("WARN", "spirit", "Decision 229")
    assert matches(block, spirit, SCOUT) and not matches(block, fnd("WARN", "spirit", "Decision 230"), SCOUT)
    assert matches(fnd("WARN", "spirit", "NS.6"), fnd("NOTE", "spirit", "NS.6"), SCOUT)
    assert matches(fnd("CONFLICT", "roadmap", "T4.30"), fnd("RELATED", "roadmap", "T4.30"), SCOUT)
    assert not matches(fnd("CONFLICT", "roadmap", "T4.30"), fnd("CONFLICT", "roadmap", "T4.29"), SCOUT)
    got = judge_fn(rev("a", "BLOCK", (block,)), rev("b", "FLAGS_FOUND", (spirit,)), COUNTING)
    assert got.outcome == "break" and len(got.under_graded) == 1


def test_a_missed_warn_is_tracked_and_capped_never_a_break() -> None:
    warn = fnd("WARN", "contradiction", "dec:117")
    got = judge_fn(rev("a", "FLAGS_FOUND", (warn,)), rev("b", "NO_FLAGS"), COUNTING)
    assert got.outcome == "agree" and got.missed_tracked == (warn,)
    conflict = fnd("CONFLICT", "roadmap", "T4.30")
    assert judge_fn(rev("a", "FLAGS_FOUND", (conflict,)), rev("b", "NO_FLAGS"), COUNTING).missed_tracked == (conflict,)
    seen = judge_fn(
        rev("a", "FLAGS_FOUND", (warn,)), rev("b", "FLAGS_FOUND", (fnd("NOTE", "spirit", "Decision 117"),)), COUNTING
    )
    assert seen.missed_tracked == ()
    facts = plan_pr(1, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])])
    prepared(facts, {"h1": REAL_FP}, {REAL_FP: [rev("is1", "FLAGS_FOUND", (warn,))]})
    got_window = window([facts])
    assert got_window.prs[0].mark == "counted" and got_window.ceilings["missed_tracked_share"] == 1.0
    assert "missed_tracked_share" in got_window.validity["breached_ceilings"]
    assert "missed_tracked_share" not in window([agree_pr(2, 300.0)]).validity["breached_ceilings"]


def test_a_missed_spirit_warn_is_a_nit_not_missed_tracked() -> None:
    spirit = fnd("WARN", "spirit", "Decision 288")
    got = judge_fn(rev("a", "FLAGS_FOUND", (spirit,)), rev("b", "NO_FLAGS"), COUNTING)
    assert got.missed_tracked == () and got.outcome == "agree"
    assert in_set(spirit, SCOUT.nit_severities) and not in_set(spirit, SCOUT.tracked_severities)


class RecordGit:
    def __init__(self, path: str, body: str) -> None:
        self.path, self.body = path, body

    def __call__(self, *args: str) -> str | None:
        if args[0] == "log" and "--diff-filter=MDR" in args:
            return ""
        if args[0] == "log" and "--diff-filter=A" in args:
            return f"@100\n{self.path}\n"
        if args[0] == "show":
            return self.body
        return None


def test_record_vocabularies_come_from_the_row() -> None:
    record = {
        "persona": PERSONA, "head_sha": "1" * 40, "change_id": "9", "in_session_run_ref": "i", "actions_run_ref": "a",
        "subject": "dec:117", "kind": "missed_tracked", "erring_lane": "actions_miss", "cause_class": "input_asymmetry",
        "deterministic_candidate": False, "check_sketch": "x", "disposed_on": "2026-11-30", "registration_sha256": "0" * 64,
    }  # fmt: skip
    name = records.record_name("1" * 40, "dec:117")
    git = RecordGit(f"audits/dual-run/{PERSONA}/{name}", yaml_dump(record))
    assert records.load_records(git, PERSONA, until=1000.0, disposition=SCOUT.disposition).names == {name}
    refused = records.load_records(git, PERSONA, until=1000.0, disposition=CODE.disposition)
    assert refused.names == set() and refused.invalid == [name]
    cite = {**record, "cause_class": "cite_gap"}
    git.body = yaml_dump(cite)
    assert records.load_records(git, PERSONA, until=1000.0, disposition=SCOUT.disposition).names == {name}
    legacy = {**record, "kind": "break", "cause_class": "test_gap", "persona": "code_reviewer"}
    git.body = yaml_dump(legacy)
    legacy_name = records.record_name("1" * 40, "dec:117")
    assert records.load_records(git, "code_reviewer", until=1000.0).invalid == []
    assert legacy_name == name


def yaml_dump(doc: dict[str, Any]) -> str:
    return yaml.safe_dump(doc)


def test_both_block_on_different_decisions_is_divergent_not_a_break() -> None:
    got = judge_fn(
        rev("a", "BLOCK", (fnd("BLOCK", "contradiction", "dec:229"),)),
        rev("b", "BLOCK", (fnd("BLOCK", "contradiction", "dec:117"),)),
        COUNTING,
    )
    assert got.outcome == "divergent_high" and len(got.unmatched_in_session) == 1 and len(got.unmatched_actions) == 1
    same = judge_fn(rev("a", "BLOCK", (fnd(),)), rev("b", "BLOCK", (fnd(),)), COUNTING)
    assert same.outcome == "agree"
    facts = plan_pr(1, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "BLOCK", (fnd(anchor="dec:117"),))])])
    prepared(facts, {"h1": REAL_FP}, {REAL_FP: [rev("is1", "BLOCK", (fnd(),))]})
    got_window = window([facts])
    assert got_window.prs[0].mark == "counted" and got_window.ceilings["divergent_high_share"] == 1.0


def test_a_plan_pr_changing_two_plans_is_multi_plan() -> None:
    facts = plan_pr(
        1, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])], paths=(PLAN_PATH, "docs/plans/PLAN-other.yaml")
    )
    prepared(facts, {"h1": REAL_FP}, {REAL_FP: [rev("is1", "NO_FLAGS")]})
    assert pairing.pair_pr(facts, ctx())[0].skip_reason == "multi_plan"
    assert window([facts]).prs[0].mark == "skipped" and window([facts]).prs[0].skip_reason == "multi_plan"
    assert window([facts]).ceilings["unpaired_share"] is None


def test_heads_sharing_a_subject_key_do_not_read_unreviewed_head() -> None:
    first = head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")], [rev("is1", "NO_FLAGS")], subject_key="k")
    second = head("h2", 300.0, [rev("litellm:gha:2/1/r", "NO_FLAGS")], [], subject_key="k")
    facts = plan_pr(1, [first, second])
    assert [r.outcome for r in pairing.pair_pr(facts, ctx())] == ["agree", "agree"]
    assert window([facts]).prs[0].mark == "counted"
    apart = head("h3", 300.0, [rev("litellm:gha:3/1/r", "NO_FLAGS")], [], subject_key="other")
    got = window(
        [
            plan_pr(
                2,
                [head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")], [rev("is1", "NO_FLAGS")], subject_key="k"), apart],
            )
        ]
    )
    assert (got.prs[0].mark, got.prs[0].uncounted_reason) == ("uncounted", "unreviewed_head")


def test_shares_are_over_distinct_judged_inputs() -> None:
    same = [
        head(f"h{n}", 200.0 + n, [rev(f"litellm:gha:{n}/1/r", "NO_FLAGS")], [rev("is1", "NO_FLAGS")], subject_key="k")
        for n in (1, 2, 3)
    ]
    lone = plan_pr(2, [head("l1", 400.0, [rev("litellm:gha:9/1/r", "NO_FLAGS")], [])])
    got = window([plan_pr(1, same), lone])
    assert got.ceilings["unpaired_share"] == 0.5


def test_two_in_session_runs_on_one_key_with_different_verdicts_are_unstable() -> None:
    facts = plan_pr(1, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "NO_FLAGS")])])
    rounds = {REAL_FP: [rev("is1", "NO_FLAGS"), rev("is2", "BLOCK", (fnd(),))]}
    prepared(facts, {"h1": REAL_FP}, rounds)
    assert pairing.pair_pr(facts, ctx())[0].skip_reason == "unstable"
    again = plan_pr(2, [head("h2", 300.0, [rev("litellm:gha:2/1/r", "NO_FLAGS")])])
    prepared(again, {"h2": REAL_FP}, {REAL_FP: [rev("is1", "NO_FLAGS"), rev("is3", "NO_FLAGS")]})
    assert pairing.pair_pr(again, ctx())[0].in_session_run_ref == "is1"


def test_plan_row_normaliser_cuts_the_anchor_at_its_first_bracket() -> None:
    row = COUNTING.model_copy(update={"match_rule": {"kind": "anchor", "normaliser": "plan_row"}})
    a = Finding("", None, "blocking", "i", "finding", "scope[file=a.py].purpose")
    b = Finding("", None, "nit", "j", "finding", "scope[file=a.py]")
    assert plan_row(a) == "scope[file=a.py]" and matches(a, b, row)
    assert not matches(a, Finding("", None, "nit", "k", "finding", "scope[file=b.py]"), row)


def test_counting_needs_a_seed_key_or_a_waiver() -> None:
    def edit(**fields: Any) -> str:
        doc = yaml.safe_load(REG_TEXT)
        doc["personas"][PERSONA].update(fields)
        return yaml.safe_dump(doc)

    base = {"status": "counting", "n": 20, "seed_key_sha256": None}
    for bad in (
        base,
        {**base, "seed_key_sha256": "xyz"},
        {**base, "seed_requirement": {"waiver": " "}},
        {**base, "seed_requirement": {"key": "seed_key_sha256"}, "seed_key_sha256": None},
    ):
        with pytest.raises(registration.RegistrationError):
            registration.parse_row(edit(**bad), PERSONA)
    assert registration.parse_row(edit(**{**base, "seed_key_sha256": "b" * 64}), PERSONA).status == "counting"
    with pytest.raises(registration.RegistrationError):
        registration.parse_row(edit(match_rule={"kind": "anchor", "normaliser": "nope"}), PERSONA)
    waived = edit(**base, seed_requirement={"waiver": "natural validity from live revise rates"})
    assert registration.parse_row(waived, PERSONA).seed_requirement["waiver"].startswith("natural")


class FakeGit:
    def __init__(self, files: dict[tuple[str, str], str], log: dict[str, list[tuple[str, int]]]) -> None:
        self.files, self.log = files, log

    def __call__(self, *args: str) -> str | None:
        if args[0] == "show":
            rev_, _, path = args[1].partition(":")
            return self.files.get((rev_, path))
        if args[0] == "rev-parse":
            rev_, _, path = args[1].partition(":")
            return self.files.get((rev_, path + "/__tree__"))
        if args[:2] == ("log", "--reverse") and args[2].startswith("--format=%H %ct"):
            paths = args[5:]
            key = paths[0] if len(paths) == 1 else "|".join(paths)
            return "".join(f"{s} {t}\n" for s, t in self.log.get(key, []))
        return None


def _watched_fixture(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[tuple[str, str], str], dict[str, list[tuple[str, int]]]]:
    monkeypatch.setattr(count, "selection_at", lambda git, rev_, persona: "enabled/high")
    files: dict[tuple[str, str], str] = {}
    for sha_ in ("c1", "c2", "c3"):
        files[(sha_, count.PROJECTION)] = "PROJECTION_VERSION = 2\n"
        files[(sha_, count.JUDGE_DIR + "/__tree__")] = "t1"
    log = {"|".join(count.watched_for(SCOUT)): [("c1", 10), ("c2", 20), ("c3", 30)]}
    return files, log


def test_reference_protocol_section_change_on_main_resets_the_count(monkeypatch: pytest.MonkeyPatch) -> None:
    files, log = _watched_fixture(monkeypatch)
    skill, plan = SCOUT.reference_protocol
    for sha_, body in (("c1", "a"), ("c2", "a"), ("c3", "b")):
        files[(sha_, skill.path)] = f"{skill.heading}\nbody\n## Next\n"
        files[(sha_, plan.path)] = f"{plan.heading}\n{body}\n## Step 9\n"
    assert count.main_resets(FakeGit(files, log), PERSONA, SCOUT) == [30.0]
    for sha_ in ("c1", "c2", "c3"):
        files[(sha_, plan.path)] = f"{plan.heading}\nsame\n## Step 9 {sha_}\n"
    assert count.main_resets(FakeGit(files, log), PERSONA, SCOUT) == []
    files[("c2", skill.path)] = f"{skill.heading}\nchanged\n## Next\n"
    assert count.main_resets(FakeGit(files, log), PERSONA, SCOUT) == [20.0, 30.0]


def test_a_watched_path_change_on_main_resets_the_count(monkeypatch: pytest.MonkeyPatch) -> None:
    files, log = _watched_fixture(monkeypatch)
    watched = SCOUT.watched_paths[0]
    for sha_, tree in (("c1", "w1"), ("c2", "w1"), ("c3", "w2")):
        files[(sha_, watched + "/__tree__")] = tree
    assert count.main_resets(FakeGit(files, log), PERSONA, SCOUT) == [30.0]
    assert watched in count.watched_for(SCOUT) and watched not in count.watched_for(CODE)


def test_unit_plan_pr_reads_only_plan_confined_prs() -> None:
    code = plan_pr(1, [head("h1", 200.0)], paths=("scripts/a.py",))
    plan = agree_pr(2, 300.0)
    assert [p.change_id for p in tool.pair_window([code, plan], ctx(SCOUT))] == ["2"]
    assert [p.change_id for p in tool.pair_window([code, plan], ctx(CODE))] == ["1"]


def test_committed_decision_scout_row_parses() -> None:
    assert SCOUT.status == "calibrating" and SCOUT.n is None and SCOUT.unit == "plan_pr"
    assert SCOUT.verdicts.blocking == ["BLOCK"] and SCOUT.subject_key == "scout_fingerprint"
    assert SCOUT.match_rule == {"kind": "anchor", "normaliser": "decision_anchor"}
    assert set(SCOUT.skip_reasons) >= {"carried", "stale_scout", "multi_plan", "no_pair"}
    assert SCOUT.ceilings["missed_tracked_share"] == 0.20 and SCOUT.validity_min_in_session_revise == 5
    for section in SCOUT.reference_protocol:
        assert section.heading in (ROOT / section.path).read_text(encoding="utf-8")
    for path in SCOUT.watched_paths:
        assert (ROOT / path).is_file()
    assert (CODE.unit, CODE.subject_key, CODE.verdicts.blocking, CODE.match_rule["kind"]) == (
        "code_pr",
        "head",
        ["REVISE"],
        "file_line",
    )
    directory = ROOT / "audits/dual-run" / PERSONA
    assert directory.is_dir()
    for path in directory.glob("*.yaml"):
        record = records.Record.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        assert records.in_vocabulary(record, records.vocabularies(SCOUT.disposition))
        assert path.name == records.record_name(record.head_sha, record.subject)


def test_plan_command_carries_the_dual_run_blindness_subsection() -> None:
    text = (ROOT / ".claude/commands/plan.md").read_text(encoding="utf-8")
    heading = "### Dual-run blindness (T4.29 c4, T4.30 c4)"
    assert heading in text and heading in [s.heading for s in SCOUT.reference_protocol]
    body = text.split(heading, 1)[1].split("\n## ", 1)[0]
    assert text.index(heading) > text.index("## Step 8") and text.index(heading) < text.index("## Step 9")
    assert "docs/contracts/persona-dual-run.yaml" in body and "calibrating" in body and "counting" in body
    assert "never read" in body and "subagent's prompt" in body and "git fetch origin main" in body
    assert "unparseable" in body
    gated = text.split("## Step 6: Project Alignment", 1)[1].split("## Step 7", 1)[0]
    assert "Dual-run blindness" not in gated
    assert count.subsection_sha(text, heading) is not None


def test_plan_blob_is_the_git_blob_sha() -> None:
    assert plan_pairing.plan_blob("") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"  # pragma: allowlist secret
    assert plan_pairing.plan_blob("hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"  # pragma: allowlist secret


def _row(**over: Any) -> Any:
    from scripts.persona_contracts.findings import FindingRow

    base: dict[str, Any] = {
        "tenant_id": None, "project_id": None, "agent_run_id": "run-1", "finding_ordinal": 0, "agent_type": "decision-scout",
        "definition_sha256": "d" * 64, "lane": "actions", "kind": "verdict", "verdict": "BLOCK", "finding_id": None,
        "severity": None, "origin": None, "anchor": None, "subject_sha": "h1", "subject_dirty": None,
        "parse_status": "parsed", "projection_version": 2, "source_event_id": None, "run_ref": "litellm:gha:1/1/r",
        "run_outcome": "verdict", "failure_id": None, "served_model": "m",
    }  # fmt: skip
    return FindingRow(**{**base, **over})


def test_actions_scout_rows_keep_kind_anchor_and_cites_through_the_plan_reader() -> None:
    rows = [
        _row(),
        _row(kind="contradiction", finding_id="contradict:229", severity="BLOCK", anchor="dec:229", finding_ordinal=1),
        _row(kind="cite", finding_id="cite:117", anchor="dec:117", finding_ordinal=2),
    ]
    got = plan_pairing.reviews(rows, "decision-scout", "actions", lambda r: r.subject_sha, VALID)["h1"][0]
    assert got.cites == ("dec:117",) and got.findings == (
        Finding("", None, "BLOCK", "contradict:229", "contradiction", "dec:229"),
    )
    inside = rev("is1", "BLOCK", (fnd(),))
    assert judge_fn(inside, got, COUNTING).outcome == "agree"
