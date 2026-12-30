"""The registered plan_critic row (rec-5762) as the dual-run tool judges it, and the /plan text the row names."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import count, pairing, plan_pairing, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review
from scripts.personas.dual_run.judge import judge as judge_fn

ROOT = Path(__file__).resolve().parents[2]
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
PERSONA = "plan_critic"
ROW = registration.parse_row(REG_TEXT, PERSONA)
CALIBRATING = ROW.model_copy(update={"status": "calibrating"})
COUNTING = ROW.model_copy(update={"status": "counting", "n": 20})
PLAN_PATH = "docs/plans/PLAN-x.yaml"
START = 100.0
TRIAL = "### Dual-run critique pairing (T4.29 c4 trial)"
PLAN_MD = (ROOT / ".claude/commands/plan.md").read_text(encoding="utf-8")


def fnd(anchor: str, severity: str = "blocking", ident: str = "i") -> Finding:
    return Finding("", None, severity, ident, "finding", anchor)


def rev(ref: str, verdict: str, findings: tuple[Finding, ...] = ()) -> Review:
    return Review(
        run_ref=ref,
        verdict=verdict,
        findings=findings,
        parsed=True,
        dirty=False,
        definition_sha256="d" * 64,
        served_model="m",
    )


def head(sha: str, at: float, act: list[Review] | None = None, ins: list[Review] | None = None, **over: Any) -> HeadFacts:
    over.setdefault("actions_created_at", at + 1)
    return HeadFacts(sha=sha, committed_at=at, in_session=ins or [], actions=act or [], **over)


def plan_pr(number: int, heads: list[HeadFacts]) -> PrFacts:
    return PrFacts(
        number=number,
        branch="claude/x",
        state="closed",
        merged_at=heads[-1].committed_at + 50,
        closed_at=heads[-1].committed_at + 50,
        changed_paths=(PLAN_PATH,),
        heads=heads,
    )


def ctx(row: Any = COUNTING) -> pairing.Context:
    return pairing.Context(row, ("agent/", "claude/", "ccr-"), lambda _t: "enabled")


def window(prs: list[PrFacts], row: Any = COUNTING) -> count.Reads:
    outcomes = tool.pair_window(prs, ctx(row))
    return count.count_window(outcomes, row, START if row.status == "counting" else None, [], 10_000.0)


def single(number: int, at: float, ins: Review, act: Review) -> PrFacts:
    return plan_pr(number, [head(f"h{number}", at, [act], [ins], subject_key=f"k{number}")])


def test_plan_critic_count_breaks_only_on_a_missed_blocking_finding() -> None:
    assert (CALIBRATING.status, ROW.n, ROW.unit, ROW.subject_key) == ("calibrating", None, "plan_pr", "plan_blob")
    blocking = (fnd("scope[a].purpose"),)
    ok1 = single(1, 200.0, rev("is1", "PROCEED"), rev("a1", "PROCEED"))
    broke = single(2, 300.0, rev("is2", "REVISE", blocking), rev("a2", "PROCEED"))
    ok2 = single(3, 400.0, rev("is3", "PROCEED"), rev("a3", "PROCEED"))
    got = window([ok1, broke, ok2])
    assert [p.mark for p in got.prs] == ["counted", "break", "counted"]
    assert got.streak == 1
    assert judge_fn(rev("is2", "REVISE", blocking), rev("a2", "PROCEED"), COUNTING).outcome == "break"
    assert judge_fn(rev("is1", "PROCEED"), rev("a1", "REVISE", blocking), COUNTING).outcome == "agree"


def test_a_nit_graded_blocking_finding_is_under_graded_on_its_plan_row() -> None:
    ins = rev("is1", "REVISE", (fnd("scope[file=a.py].purpose", "blocking", "b1"),))
    act = rev("a1", "PROCEED", (fnd("scope[file=a.py]", "nit", "n1"),))
    result = judge_fn(ins, act, COUNTING)
    assert result.outcome == "break" and [f.finding_id for f in result.under_graded] == ["b1"]
    facts = single(1, 200.0, ins, act)
    detail = pairing.pair_pr(facts, ctx())[0].detail
    assert ("under_graded", "b1") in detail["disagreements"]
    other = rev("a2", "PROCEED", (fnd("scope[file=b.py]", "nit", "n2"),))
    assert judge_fn(ins, other, COUNTING).under_graded == ()


def test_nits_actions_only_and_divergent_rows_never_break() -> None:
    nit = (fnd("scope[a].purpose", "nit"),)
    assert judge_fn(rev("i", "PROCEED", nit), rev("a", "PROCEED", nit), COUNTING).outcome == "agree"
    only = (fnd("scope[b].purpose"),)
    assert judge_fn(rev("i", "PROCEED"), rev("a", "REVISE", only), COUNTING).outcome == "agree"
    ins = rev("i", "REVISE", (fnd("scope[a].purpose"),))
    act = rev("a", "REVISE", (fnd("scope[b].purpose"),))
    assert judge_fn(ins, act, COUNTING).outcome == "divergent_high"
    got = window([single(1, 200.0, ins, act), single(2, 300.0, rev("i2", "PROCEED", nit), rev("a2", "PROCEED"))])
    assert [p.mark for p in got.prs] == ["counted", "counted"] and got.streak == 2


def test_an_update_branch_head_reads_update_branch_before_plan_blob() -> None:
    first = head("h1", 200.0, [rev("a1", "PROCEED")], [rev("is1", "PROCEED")], subject_key="k")
    merge = head("h2", 300.0, [rev("a2", "PROCEED")], [], subject_key="k", update_branch=True)
    later = head("h3", 400.0, [rev("a3", "PROCEED")], [], subject_key="k")
    results = pairing.pair_pr(plan_pr(1, [first, merge, later]), ctx())
    assert [(r.outcome, r.skip_reason) for r in results] == [("agree", None), ("skipped", "update_branch"), ("agree", None)]
    assert window([plan_pr(2, [first, merge, later])]).prs[0].mark == "counted"


def _series_pr(number: int = 1) -> PrFacts:
    first = head("h1", 200.0, [rev("a1", "PROCEED")], [rev("is1", "PROCEED")], subject_key="k1")
    after = head("h2", 300.0, [rev("a2", "PROCEED")], [], subject_key="k2")
    return plan_pr(number, [first, after])


def test_a_head_after_the_series_proceed_reads_post_series() -> None:
    results = pairing.pair_pr(_series_pr(), ctx())
    assert [r.skip_reason for r in results] == [None, "post_series"]
    got = window([_series_pr()])
    assert got.prs[0].mark == "counted" and got.ceilings["unpaired_share"] == 0.0
    lone = plan_pr(2, [head("h9", 200.0, [rev("a9", "PROCEED")], [], subject_key="k9")])
    assert pairing.pair_pr(lone, ctx())[0].skip_reason == "no_pair"
    revised = plan_pr(
        3,
        [
            head("h5", 200.0, [rev("a5", "REVISE")], [rev("is5", "REVISE", (fnd("scope[a]"),))], subject_key="k5"),
            head("h6", 300.0, [rev("a6", "PROCEED")], [], subject_key="k6"),
        ],
    )
    assert pairing.pair_pr(revised, ctx())[1].skip_reason == "no_pair"


def test_a_row_without_post_series_heads_keeps_unreviewed_head() -> None:
    plain = COUNTING.model_copy(update={"post_series_heads": None})
    assert [r.skip_reason for r in pairing.pair_pr(_series_pr(), ctx(plain))] == [None, "no_pair"]
    got = window([_series_pr()], plain)
    assert (got.prs[0].mark, got.prs[0].uncounted_reason) == ("uncounted", "unreviewed_head")
    code = registration.parse_row(REG_TEXT, "code_reviewer")
    assert code.post_series_heads is None and ROW.post_series_heads == "skip"


def test_plan_md_opens_a_draft_pr_and_marks_it_ready_at_proceed() -> None:
    step8 = PLAN_MD.split("## Step 8", 1)[1].split("## Step 9", 1)[0]
    step9 = PLAN_MD.split("## Step 9", 1)[1].split("## Step 10", 1)[0]
    step11 = PLAN_MD.split("## Step 11", 1)[1].split("## Step 12", 1)[0]
    assert "draft=true" in step8 and 'title="plan({slug}): <summary>"' in step8 and "close the draft plan PR" in step8
    assert "validate_plan_documents" in step8 and "exempt" in step8
    assert "Never rewrite the history of an open plan PR" in step9 and "update-branch" in step9
    assert "update-branch" in step11 and "git pull --ff-only" in step11 and "markPullRequestReadyForReview" in step11
    assert "git rebase origin/main" not in step11 and "--force-with-lease" not in step11
    assert "Mark the draft ready" in step11
    doc = yaml.safe_load((ROOT / "docs/contracts/coordinator.yaml").read_text(encoding="utf-8"))
    wake = " ".join(str(doc["coordinator_operations"]["dependency_wakeups"]).split())
    assert "update-branch" in wake and "never rebase or force-push" in wake


def test_nothing_counts_while_the_plan_critic_row_is_calibrating() -> None:
    assert CALIBRATING.status == "calibrating"
    blocking = (fnd("scope[a].purpose"),)
    prs = [
        single(1, 200.0, rev("is1", "PROCEED"), rev("a1", "PROCEED")),
        single(2, 300.0, rev("is2", "REVISE", blocking), rev("a2", "PROCEED")),
    ]
    got = window(prs, CALIBRATING)
    assert [(p.mark, p.uncounted_reason) for p in got.prs] == [("uncounted", "calibrating")] * 2 and got.streak == 0


def _edit(**fields: Any) -> str:
    doc = yaml.safe_load(REG_TEXT)
    doc["personas"][PERSONA].update(fields)
    return yaml.safe_dump(doc)


def test_the_plan_critic_row_keeps_the_n_floor_and_a_seed_waiver() -> None:
    assert ROW.seed_requirement.get("waiver", "").strip() and ROW.seed_key_sha256 is None
    assert registration.parse_row(_edit(status="counting", n=registration.N_MIN), PERSONA).n == registration.N_MIN
    for bad in (
        {"status": "counting", "n": registration.N_MIN - 1},
        {"status": "counting", "n": None},
        {"status": "counting", "n": registration.N_MIN, "seed_requirement": {"waiver": " "}},
        {"post_series_heads": "keep"},
    ):
        with pytest.raises(registration.RegistrationError):
            registration.parse_row(_edit(**bad), PERSONA)
    assert ROW.verdicts.blocking == ["REVISE"] and ROW.match_rule == {"kind": "anchor", "normaliser": "plan_row"}
    assert ROW.validity_min_in_session_revise == 10 and "post_series" in ROW.skip_reasons


def test_the_trial_subsection_the_row_names_exists_and_hashes() -> None:
    headings = [s.heading for s in ROW.reference_protocol]
    assert TRIAL in headings and "### Dual-run blindness (T4.29 c4, T4.30 c4)" in headings
    for section in ROW.reference_protocol:
        text = (ROOT / section.path).read_text(encoding="utf-8")
        assert count.subsection_sha(text, section.heading) is not None
    assert PLAN_MD.index(TRIAL) > PLAN_MD.index("## Step 9") and PLAN_MD.index(TRIAL) < PLAN_MD.index("## Step 10")
    body = PLAN_MD.split(TRIAL, 1)[1].split("\n#", 1)[0]
    assert "git fetch origin main" in body and "personas.plan_critic" in body and "unparseable" in body
    assert "clean pushed head" in body and "write nothing in the checkout" in body and "subject_dirty" in body
    assert "Dual-run blindness (T4.29 c4, T4.30 c4)" in body and "persona-verdict/plan_critic" in body


def _row(**over: Any) -> Any:
    from scripts.persona_contracts.findings import FindingRow

    base: dict[str, Any] = {
        "tenant_id": None, "project_id": None, "agent_run_id": "run-1", "finding_ordinal": 0, "agent_type": "plan-critique",
        "definition_sha256": "d" * 64, "lane": "in_session", "kind": "verdict", "verdict": "REVISE", "finding_id": None,
        "severity": None, "origin": None, "anchor": None, "subject_sha": "h1", "subject_dirty": False,
        "parse_status": "parsed", "projection_version": 2, "source_event_id": None, "run_ref": "is-run-1",
        "run_outcome": "verdict", "failure_id": None, "served_model": "m",
    }  # fmt: skip
    return FindingRow(**{**base, **over})


def test_plan_blob_heads_read_their_in_session_rows_by_head(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.persona_contracts import findings_read
    from scripts.telemetry_capture import read_route

    rows = [
        _row(),
        _row(kind="finding", finding_id="PCD-01", severity="blocking", anchor="scope[a].purpose", finding_ordinal=1),
    ]
    seen: dict[str, Any] = {}

    def spy_pr_facts(
        get: Any, repo: str, number: int, actions: Any, in_session: Any, index: Any, pr: Any, *rest: Any
    ) -> PrFacts:
        seen["in_session"] = in_session
        return plan_pr(number, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "PROCEED")])])

    reg = registration.Registration(PERSONA, ROW, "0" * 64, ())
    pr_doc = {"created_at": "2026-11-28T08:00:00Z", "merged_at": "2026-11-28T12:00:00Z", "closed_at": "2026-11-28T12:00:00Z"}
    monkeypatch.setattr(tool, "make_git", lambda root: None)
    monkeypatch.setattr(tool.registration, "load_registration", lambda git, persona: reg)
    monkeypatch.setattr(tool, "window_pr_numbers", lambda *a: ([7], {7: 1.0}, {}, {}))
    monkeypatch.setattr(tool, "_single", lambda get, path: pr_doc)
    monkeypatch.setattr(tool, "_list", lambda get, path: [{"filename": "docs/plans/PLAN-x.yaml"}])
    monkeypatch.setattr(tool, "earliest_run", lambda *a: None)
    monkeypatch.setattr(tool, "read_day", lambda: "2026-11-30")
    monkeypatch.setattr(tool, "pr_facts", spy_pr_facts)
    monkeypatch.setattr(tool, "_show_at", lambda git, repo: lambda rev, path: None)
    monkeypatch.setattr(tool.pairing, "branch_prefixes", lambda git: ("claude/",))
    monkeypatch.setattr(tool.pairing, "advisory_reader", lambda git, persona: lambda _t: "enabled")
    monkeypatch.setattr(tool.count, "main_resets", lambda git, persona, *r: [])
    monkeypatch.setattr(tool, "tree_hash", lambda *a: None)
    monkeypatch.setattr(tool, "read_back", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda root: 1)
    monkeypatch.setattr(findings_read, "read_actions", lambda *a: ([], []))
    monkeypatch.setattr(findings_read, "read_in_session_subjects", lambda *a: (rows, {}))
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: type("R", (), {"named": None})())
    monkeypatch.setattr(read_route, "content_reader", lambda profile: None)
    assert tool.run(PERSONA, "2026-11-28", "2026-11-28", None) == {"ok": True}
    got = seen["in_session"]["h1"]
    assert [r.run_ref for r in got] == ["is-run-1"] and got[0].verdict == "REVISE"
    assert [(f.severity, f.anchor) for f in got[0].findings] == [("blocking", "scope[a].purpose")]
    nit_graded = rev("a1", "PROCEED", (fnd("scope[a]", "nit", "n1"),))
    assert [f.finding_id for f in judge_fn(got[0], nit_graded, COUNTING).under_graded] == ["PCD-01"]


def test_a_plan_critic_head_takes_its_plan_blob_key_without_a_fingerprint_row() -> None:
    text = "slug: x\ngate_rounds: []\n"
    facts = plan_pr(1, [head("h1", 200.0, [rev("a1", "PROCEED")])])
    plan_pairing.enrich(facts, ROW, PERSONA, lambda sha, path: text, lambda base: None, {})
    assert facts.heads[0].subject_key == plan_pairing.plan_blob(text)
    twin = plan_pr(2, [head("h2", 200.0, [rev("a2", "PROCEED")])])
    plan_pairing.enrich(twin, ROW, PERSONA, lambda sha, path: text, lambda base: None, {})
    assert twin.heads[0].subject_key == facts.heads[0].subject_key
    scout = registration.parse_row(REG_TEXT, "decision_scout")
    plain = plan_pr(3, [head("h3", 200.0, [rev("a3", "PROCEED")])])
    plan_pairing.enrich(plain, scout, "decision_scout", lambda sha, path: text, lambda base: None, {})
    assert plain.heads[0].subject_key is None


def test_a_dirty_plan_critic_round_reads_no_pair() -> None:
    dirty = rev("is1", "PROCEED")
    dirty = Review(**{**dirty.__dict__, "dirty": True})
    facts = plan_pr(1, [head("h1", 200.0, [rev("a1", "PROCEED")], [dirty], subject_key="k")])
    assert pairing.pair_pr(facts, ctx())[0].skip_reason == "no_pair"
    scout = registration.parse_row(REG_TEXT, "decision_scout")
    again = plan_pr(2, [head("h2", 200.0, [rev("a2", "PROCEED")], [dirty], subject_key="k")])
    assert pairing.pair_pr(again, ctx(scout))[0].outcome == "agree"


def test_a_rescout_required_check_reads_not_routed() -> None:
    import json

    from scripts.persona_contracts import findings_read
    from scripts.personas import post_verdict

    assert findings_read.RESCOUT_TITLE == post_verdict.RESCOUT_TITLE
    sha = "a" * 40
    check = {
        "id": 5,
        "name": "persona-verdict/plan_critic",
        "app": {"id": 55},
        "output": {"text": "", "title": findings_read.RESCOUT_TITLE},
    }

    def get(path: str) -> tuple[int, bytes]:
        if "/actions/workflows/" in path:
            return 200, json.dumps(
                {"workflow_runs": [{"display_title": f"persona-verdict pull_request {sha}", "conclusion": "failure"}]}
            ).encode()
        return 200, json.dumps({"check_runs": [check]}).encode()

    _rows, gaps = findings_read.read_actions(get, "o/r", 55, "2026-12-01", "2026-12-01")
    assert gaps == [{"head_sha": sha, "route": "plan_critic", "reason": "rescout_required"}]
    assert plan_pairing.rescout_heads(gaps, PERSONA) == frozenset({sha})
    assert plan_pairing.rescout_heads(gaps, "decision_scout") == frozenset()

    def build(attempt: list[Review]) -> PrFacts:
        facts = plan_pr(1, [head(sha, 200.0, attempt, runs=[{"conclusion": "failure"}], ci_runs=[{"conclusion": "failure"}])])
        plan_pairing.enrich(facts, ROW, PERSONA, lambda s_, p_: "slug: x\n", lambda base: None, {}, {}, frozenset({sha}))
        return facts

    got = window([build([])])
    assert got.prs[0].heads[0].skip_reason == "not_routed"
    assert got.ceilings["no_verdict_share"] is None and got.unjudged_revise_heads == []
    paired = window([plan_pr(2, [head(sha, 200.0, [rev("a1", "PROCEED")], [rev("is1", "PROCEED")])])])
    again = build([rev("a1", "PROCEED")])
    again.heads[0].in_session = [rev("is1", "PROCEED")]
    assert pairing.pair_pr(again, ctx())[0].outcome == "agree" and paired.prs[0].mark == "counted"


def test_run_passes_rescout_heads_to_enrich(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.persona_contracts import findings_read
    from scripts.telemetry_capture import read_route

    seen: dict[str, Any] = {}

    def spy_enrich(*args: Any) -> None:
        seen["rescout"] = args[7] if len(args) > 7 else None

    reg = registration.Registration(PERSONA, ROW, "0" * 64, ())
    pr_doc = {"created_at": "2026-11-28T08:00:00Z", "merged_at": "2026-11-28T12:00:00Z", "closed_at": "2026-11-28T12:00:00Z"}
    monkeypatch.setattr(tool, "make_git", lambda root: None)
    monkeypatch.setattr(tool.registration, "load_registration", lambda git, persona: reg)
    monkeypatch.setattr(tool, "window_pr_numbers", lambda *a: ([7], {7: 1.0}, {}, {}))
    monkeypatch.setattr(tool, "_single", lambda get, path: pr_doc)
    monkeypatch.setattr(tool, "_list", lambda get, path: [{"filename": "docs/plans/PLAN-x.yaml"}])
    monkeypatch.setattr(tool, "earliest_run", lambda *a: None)
    monkeypatch.setattr(tool, "read_day", lambda: "2026-11-30")
    monkeypatch.setattr(tool, "pr_facts", lambda *a: plan_pr(7, [head("h1", 200.0, [rev("litellm:gha:1/1/r", "PROCEED")])]))
    monkeypatch.setattr(tool, "_show_at", lambda git, repo: lambda rev, path: None)
    monkeypatch.setattr(tool.plan_pairing, "enrich", spy_enrich)
    monkeypatch.setattr(tool.pairing, "branch_prefixes", lambda git: ("claude/",))
    monkeypatch.setattr(tool.pairing, "advisory_reader", lambda git, persona: lambda _t: "enabled")
    monkeypatch.setattr(tool.count, "main_resets", lambda git, persona, *r: [])
    monkeypatch.setattr(tool, "tree_hash", lambda *a: None)
    monkeypatch.setattr(tool, "read_back", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda root: 1)
    gap = {"head_sha": "h1", "route": PERSONA, "reason": "rescout_required"}
    monkeypatch.setattr(findings_read, "read_actions", lambda *a: ([], [gap]))
    monkeypatch.setattr(findings_read, "read_in_session_subjects", lambda *a: ([], {}))
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: type("R", (), {"named": None})())
    monkeypatch.setattr(read_route, "content_reader", lambda profile: None)
    assert tool.run(PERSONA, "2026-11-28", "2026-11-28", None) == {"ok": True}
    assert seen["rescout"] == frozenset({"h1"})


def test_plan_md_holds_the_next_push_until_the_previous_heads_run_completes() -> None:
    body = PLAN_MD.split(TRIAL, 1)[1].split("\n#", 1)[0]
    assert "without waiting for the advisory run" not in body
    for needle in (
        "Push hold",
        "persona-verdict.yml/runs",
        "| .status'",
        "@{u}",
        "completed",
        "20 minutes",
        "self-wake",
        "never sleep or poll",
        "push once",
        "rec-5877",
    ):
        assert needle in body, needle
    blindness = PLAN_MD.split("### Dual-run blindness (T4.29 c4, T4.30 c4)", 1)[1].split("\n#", 1)[0]
    assert "push hold" in blindness and "status-only" in blindness
    step9 = PLAN_MD.split("## Step 9", 1)[1].split("## Step 10", 1)[0]
    step10 = PLAN_MD.split("## Step 10", 1)[1].split("## Step 11", 1)[0]
    step11 = PLAN_MD.split("## Step 11", 1)[1].split("## Step 12", 1)[0]
    for step in (step9, step10):
        assert "Commit each revision immediately" in step and "push hold" in step
    assert "push hold" in step11


def test_push_hold_reads_unfiltered_run_listings() -> None:
    body = PLAN_MD.split(TRIAL, 1)[1].split("\n#", 1)[0]
    paragraph = next(p for p in body.split("\n\n") if p.startswith("Push hold"))
    spans = [s for s in re.findall(r"`([^`]*)`", paragraph) if "actions/workflows/" in s]
    assert len(spans) == 1
    span = spans[0]
    assert "persona-verdict.yml/runs" in span
    assert re.findall(r"-f \S+", span) == ["-f per_page=100"]
    assert "--paginate" not in span
    assert '.display_title == "persona-verdict pull_request <previous head>"' in span
    assert "rec-5909" in paragraph


def _push_pr(*later: HeadFacts) -> tuple[PrFacts, HeadFacts]:
    run = {"created_at": 210.0, "updated_at": 260.0, "conclusion": "success"}
    ci = {"created_at": 201.0, "updated_at": 205.0, "conclusion": "success"}
    first = head("h1", 200.0, ins=[rev("i1", "REVISE")], runs=[run], ci_runs=[ci])
    return plan_pr(1, [first, *later]), first


def _next(at: float, ci: float | None = None, run: float | None = None, tip: bool = True) -> HeadFacts:
    ci_runs = [{"created_at": ci, "updated_at": ci + 5, "conclusion": "success"}] if ci is not None else []
    runs = [{"created_at": run, "updated_at": run + 5, "conclusion": "success"}] if run is not None else []
    return head("h2", at, runs=runs, ci_runs=ci_runs, is_tip=tip)


def test_a_head_whose_run_ended_before_the_next_push_is_not_cancelled_by_push() -> None:
    pr, first = _push_pr(_next(250.0, ci=300.0))
    assert pairing.actions_loss(pr, first) == "not_routed"
    pr, first = _push_pr(_next(250.0, ci=255.0))
    assert pairing.actions_loss(pr, first) == "cancelled_by_push"
    pr, first = _push_pr(_next(250.0, run=255.0))
    assert pairing.actions_loss(pr, first) == "cancelled_by_push"
    pr, first = _push_pr(_next(250.0, ci=300.0, run=255.0))
    assert pairing.actions_loss(pr, first) == "not_routed"
    pr, first = _push_pr(_next(250.0))
    assert pairing.actions_loss(pr, first) == "cancelled_by_push"
    pr, first = _push_pr(_next(250.0, ci=300.0, tip=False), head("h3", 255.0))
    assert pairing.actions_loss(pr, first) == "cancelled_by_push"
    pr, first = _push_pr(_next(250.0, ci=300.0))
    pr.heads[1].ci_runs[0]["created_at"] = None
    assert pairing.actions_loss(pr, first) == "cancelled_by_push"


def _read_back(prs: list[PrFacts], row: Any, persona: str) -> dict[str, Any]:
    outcomes = tool.pair_window(prs, ctx(row))
    reg = registration.Registration(persona, row, "0" * 64, ())
    return tool.read_back(
        lambda *a: "", reg, outcomes, window={"from": "d", "to": "d"}, until=10_000.0, main_resets=[], judge_tree=None
    )


def _revise_flags(out: dict[str, Any]) -> dict[str, list[Any]]:
    return {p["change_id"]: [h["in_session_revise"] for h in p["heads"]] for p in out["prs"]}


def test_the_read_back_prints_the_n_rule_inputs() -> None:
    block = (fnd("scope[a].purpose"),)

    def both(sha: str, at: float, verdict: str, key: str) -> HeadFacts:
        found = block if verdict == "REVISE" else ()
        return head(sha, at, [rev(f"a-{sha}", verdict, found)], [rev(f"i-{sha}", verdict, found)], subject_key=key)

    open_pr = plan_pr(4, [both("h4", 400.0, "REVISE", "k4")])
    open_pr.state, open_pr.merged_at, open_pr.closed_at = "open", None, None
    prs = [
        plan_pr(1, [both("h1", 100.0, "REVISE", "k1")]),
        plan_pr(2, [both("h2", 200.0, "PROCEED", "k2"), head("h2b", 210.0, subject_key="k2b")]),
        plan_pr(3, [head("h3", 300.0, ins=[rev("i-h3", "REVISE", block)], subject_key="k3")]),
        open_pr,
        plan_pr(
            5,
            [head("h5a", 500.0, ins=[rev("i-h5a", "REVISE", block)], subject_key="k5a"), both("h5b", 510.0, "PROCEED", "k5b")],
        ),
    ]
    out = _read_back(prs, ROW, PERSONA)
    assert out["n_rule_inputs"] == {
        "revise_prs": 1,
        "paired_prs": 3,
        "revise_pr_ids": ["1"],
        "paired_pr_ids": ["1", "2", "5"],
    }
    assert _revise_flags(out) == {"1": [True], "2": [False, None], "3": [True], "4": [True], "5": [True, False]}

    code_row = registration.parse_row(REG_TEXT, "code_reviewer")

    def code_pr(number: int, h: HeadFacts, state: str = "closed") -> PrFacts:
        pr = plan_pr(number, [h])
        pr.changed_paths, pr.state = ("scripts/a.py",), state
        if state == "open":
            pr.merged_at = pr.closed_at = None
        return pr

    def code_head(sha: str, verdict: str) -> HeadFacts:
        found = block if verdict == "REVISE" else ()
        return head(sha, 100.0, [rev(f"a-{sha}", verdict, found)], [rev(f"i-{sha}", verdict, found)])

    code = [
        code_pr(11, code_head("c11", "REVISE")),
        code_pr(12, code_head("c12", "PROCEED")),
        code_pr(13, code_head("c13", "REVISE"), "open"),
    ]
    out = _read_back(code, code_row, "code_reviewer")
    assert out["n_rule_inputs"] == {
        "revise_prs": 1,
        "paired_prs": 2,
        "revise_pr_ids": ["11"],
        "paired_pr_ids": ["11", "12"],
    }
    assert _revise_flags(out) == {"11": [True], "12": [False], "13": [True]}
