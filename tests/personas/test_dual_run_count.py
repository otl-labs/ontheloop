"""rec-5766: last-segment break and straddle, registered anchors and file-level matching, registered uncounted reasons."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.persona_contracts.findings import FindingRow
from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import count, pairing, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review
from scripts.personas.dual_run.judge import judge as judge_fn

ROOT = Path(__file__).resolve().parents[2]
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
BASE = registration.parse_row(REG_TEXT, "code_reviewer")
COUNTING = BASE.model_copy(update={"status": "counting", "n": 20, "seed_key_sha256": "a" * 64})
START = 100.0


def _rev(ref: str, verdict: str, findings: tuple[Finding, ...] = (), **over: Any) -> Review:
    fields: dict[str, Any] = {"definition_sha256": "d" * 64, "served_model": "m", "dirty": False, "parsed": True}
    fields.update(over)
    return Review(run_ref=ref, verdict=verdict, findings=findings, **fields)


def _head(sha: str, at: float, verdict: str = "PROCEED", model: str = "m", ref: int = 1) -> HeadFacts:
    ins = [
        _rev(
            f"is{ref}", "REVISE" if verdict == "REVISE" else "PROCEED", (Finding("a.py", 10, "High"),) * (verdict == "REVISE")
        )
    ]
    act = [_rev(f"litellm:gha:{ref}/1/run/1/run", "PROCEED", served_model=model)]
    return HeadFacts(sha=sha, committed_at=at, in_session=ins, actions=act, actions_created_at=at + 1)


def _pr(number: int, heads: list[HeadFacts], **over: Any) -> PrFacts:
    fields: dict[str, Any] = {
        "branch": "claude/x",
        "state": "closed",
        "merged_at": heads[-1].committed_at + 50,
        "closed_at": heads[-1].committed_at + 50,
        "changed_paths": ("scripts/a.py",),
    }
    fields.update(over)
    return PrFacts(number=number, heads=heads, **fields)


def _window(prs: list[PrFacts], resets: list[float]) -> count.Reads:
    ctx = pairing.Context(COUNTING, ("agent/", "claude/", "ccr-"), lambda _t: "enabled")
    return count.count_window(tool.pair_window(prs, ctx), COUNTING, START, resets, 10_000.0)


def test_a_break_in_an_older_segment_does_not_mark_a_straddling_pr_break() -> None:
    straddler = _pr(1, [_head("h1", 200.0, "REVISE", ref=1), _head("h2", 400.0, ref=2)])
    got = _window([straddler], [300.0])
    assert (got.prs[0].mark, got.prs[0].uncounted_reason) == ("uncounted", "straddle")
    inside = _pr(2, [_head("h3", 400.0, "REVISE", ref=3)])
    assert _window([inside], [300.0]).prs[0].mark == "break"


def test_a_wholly_older_breaking_pr_ending_late_keeps_the_later_streak() -> None:
    older = _pr(1, [_head("o1", 200.0, "REVISE", ref=1)], merged_at=9000.0, closed_at=9000.0)
    newer = [_pr(n, [_head(f"n{n}", 400.0 + n, ref=n)]) for n in (2, 3)]
    got = _window([older, *newer], [300.0])
    assert (got.prs[0].mark, got.prs[0].uncounted_reason, got.streak) == ("uncounted", "straddle", 2)


def _fr(anchor: str, severity: str = "High") -> FindingRow:
    return FindingRow(
        None, None, "r", 0, "code_reviewer", None, "in_session", "finding", None, None, severity, None, anchor,
        None, False, "parsed", 1, None, "r", "verdict", None, None,
    )  # fmt: skip


def test_a_registered_anchor_matches_within_the_line_tolerance() -> None:
    a, b, far = (tool.finding_of(_fr(x)) for x in ("scripts/a.py:42", "scripts/a.py:45", "scripts/a.py:60"))
    assert (a.file, a.line, b.line) == ("scripts/a.py", 42, 45)
    assert judge_fn(_rev("i", "REVISE", (a,)), _rev("a", "REVISE", (b,)), COUNTING).outcome == "agree"
    assert judge_fn(_rev("i", "REVISE", (a,)), _rev("a", "REVISE", (far,)), COUNTING).outcome == "divergent_high"
    idshape = tool.finding_of(_fr("scripts/a.py:42:testing"))
    assert (idshape.file, idshape.line) == ("scripts/a.py", 42)
    ranged = tool.finding_of(_fr("scripts/a.py:10-20"))
    assert ranged.line is None


def test_a_file_level_finding_matches_on_file_alone() -> None:
    lineless = tool.finding_of(_fr("scripts/a.py"))
    assert (lineless.file, lineless.line) == ("scripts/a.py", None)
    high = tool.finding_of(_fr("scripts/a.py:42"))
    assert judge_fn(_rev("i", "REVISE", (high,)), _rev("a", "REVISE", (lineless,)), COUNTING).outcome == "agree"
    med = tool.finding_of(_fr("scripts/a.py", "Medium"))
    got = judge_fn(_rev("i", "REVISE", (high,)), _rev("a", "PROCEED", (med,)), COUNTING)
    assert (got.outcome, len(got.under_graded)) == ("break", 1)
    other = tool.finding_of(_fr("scripts/b.py"))
    assert judge_fn(_rev("i", "REVISE", (high,)), _rev("a", "REVISE", (other,)), COUNTING).outcome == "divergent_high"
    empty = Finding("", None, "High")
    assert judge_fn(_rev("i", "REVISE", (empty,)), _rev("a", "REVISE", (empty,)), COUNTING).outcome == "divergent_high"
    bare = COUNTING.model_copy(update={"match_rule": {"kind": "file_line", "same_file": True, "line_tolerance": 5}})
    assert judge_fn(_rev("i", "REVISE", (high,)), _rev("a", "REVISE", (lineless,)), bare).outcome == "divergent_high"
    doc = yaml.safe_load(REG_TEXT)
    doc["personas"]["code_reviewer"]["match_rule"]["file_level"] = "same_line"
    with pytest.raises(registration.RegistrationError):
        registration.parse_row(yaml.safe_dump(doc), "code_reviewer")


def _emitted_reasons(tree: ast.AST) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            names = [t for t in node.targets if isinstance(t, ast.Attribute) and t.attr == "uncounted_reason"]
            nested = [
                e for t in node.targets if isinstance(t, ast.Tuple | ast.List) for e in ast.walk(t)
                if isinstance(e, ast.Attribute) and e.attr == "uncounted_reason"
            ]  # fmt: skip
            assert not nested, "tuple target writes uncounted_reason"
            if names:
                assert len(node.targets) == 1
                assert isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                out.add(node.value.value)
        elif isinstance(node, ast.AugAssign | ast.AnnAssign):
            tgt = node.target
            assert not (isinstance(tgt, ast.Attribute) and tgt.attr == "uncounted_reason")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
            assert not any(isinstance(a, ast.Constant) and a.value == "uncounted_reason" for a in node.args)
    return out


def test_emitted_uncounted_reasons_are_registered() -> None:
    emitted = _emitted_reasons(ast.parse((ROOT / "scripts/personas/dual_run/count.py").read_text(encoding="utf-8")))
    assert "calibrating" in emitted and len(emitted) >= 5
    personas = yaml.safe_load(REG_TEXT)["personas"]
    assert personas
    for persona in personas:
        row = registration.parse_row(REG_TEXT, persona)
        assert set(row.uncounted_reasons) == emitted, persona
    doc = yaml.safe_load(REG_TEXT)
    del doc["personas"]["code_reviewer"]["uncounted_reasons"]
    with pytest.raises(registration.RegistrationError):
        registration.parse_row(yaml.safe_dump(doc), "code_reviewer")


def _neutral_outcome(change: str, reason: str | None, head_sha: str) -> count.PrOutcome:
    from scripts.personas.dual_run.judge import HeadResult

    outcome = "agree" if reason is None else "skipped"
    head = HeadResult(head_sha, None, None, outcome, skip_reason=reason, created_at=200.0, subject_key=head_sha)
    return count.PrOutcome(change, "closed", 300.0, [head])


def test_neutral_heads_sit_in_no_share_denominator() -> None:
    reasons = [None, "cancelled_by_push", "update_branch", "post_series", "unstable", "advisory_disabled", "not_routed"]
    prs = [_neutral_outcome(f"pr{i}", r, f"h{i}") for i, r in enumerate(reasons)]
    got = count.count_window(prs, COUNTING, START, [], 10_000.0)
    assert got.ceilings["no_verdict_share"] == 0.5 and got.ceilings["unpaired_share"] == 0.0


def test_an_unstable_in_session_head_counts_as_a_changed_variance_head() -> None:
    def unstable(sha: str, ref: int, pr: int) -> PrFacts:
        ins = [_rev(f"is{ref}a", "PROCEED"), _rev(f"is{ref}b", "REVISE", (Finding("a.py", 10, "High"),))]
        act = [_rev(f"litellm:gha:{ref}/1/run/1/run", "PROCEED")]
        return _pr(
            pr, [HeadFacts(sha=sha, committed_at=200.0 + pr, in_session=ins, actions=act, actions_created_at=201.0 + pr)]
        )

    one = _window([unstable("u1", 1, 1)], [])
    assert one.prs[0].heads[0].skip_reason == "unstable"
    assert (one.variance["heads_with_repeats"], one.variance["heads_changed"]) == (1, 1)
    two = _window([unstable("u1", 1, 1), unstable("u2", 2, 2)], [])
    assert two.variance["heads_changed"] == 2 and two.variance["untrusted"] is True
    shared = _pr(
        3,
        [
            HeadFacts(
                sha=sha,
                committed_at=at,
                in_session=unstable(sha, 5, 5).heads[0].in_session,
                actions=[_rev("x", "PROCEED")],
                actions_created_at=at + 1,
                subject_key="same",
            )
            for sha, at in (("s1", 200.0), ("s2", 300.0))
        ],
    )
    assert _window([shared], []).variance["heads_changed"] == 1


def _round(ref: str, verdict: str, event: str | None, **over: Any) -> Review:
    findings = (Finding("a.py", 10, "High"),) * (verdict == "REVISE")
    return _rev(ref, verdict, findings, source_event_id=event, **over)


def _pair(in_session: list[Review], row: Any = COUNTING) -> Any:
    head = HeadFacts(
        sha="h1",
        committed_at=200.0,
        in_session=in_session,
        actions=[_rev("litellm:gha:1/1/run/1/run", "PROCEED")],
        actions_created_at=201.0,
    )
    pr = _pr(1, [head])
    ctx = pairing.Context(row, ("agent/", "claude/", "ccr-"), lambda _t: "enabled")
    return pairing.pair_head(pr, head, ctx), pr, ctx


def test_a_repeat_on_another_served_model_is_not_read_as_the_heads_repeat() -> None:
    original = _round("zz-original", "PROCEED", "01A", served_model="opus")
    repeat = _round("aa-repeat", "REVISE", "01B", served_model="sonnet")
    result, pr, ctx = _pair([repeat, original])
    assert result.skip_reason is None and result.in_session_run_ref == "zz-original"
    assert result.detail["variance_changed"] is False and result.detail["repeats"] is False
    assert result.detail["in_session_dropped"] == 1
    reads = count.count_window(tool.pair_window([pr], ctx), COUNTING, START, [], 10_000.0)
    assert reads.variance["heads_changed"] == 0 and reads.variance["in_session_dropped_heads"] == 1
    same = _round("aa-repeat", "REVISE", "01B", served_model="opus")
    again, _, _ = _pair([same, original])
    assert again.skip_reason == "unstable" and again.detail["variance_changed"] is True
    assert "in_session_dropped" not in again.detail


def test_a_repeat_on_another_definition_is_dropped() -> None:
    original = _round("o", "PROCEED", "01A")
    other_def = _round("r1", "REVISE", "01B", definition_sha256="e" * 64)
    no_model = _round("r2", "REVISE", "01C", served_model=None)
    result, _, _ = _pair([original, other_def, no_model])
    assert result.skip_reason is None and result.in_session_run_ref == "o"
    assert result.detail["in_session_dropped"] == 2 and result.detail["repeats"] is False


def test_the_original_is_the_earliest_usable_final_text() -> None:
    early_unusable = _round("u", "PROCEED", "01A", served_model="other", parsed=False)
    original = _round("o", "PROCEED", "01B")
    untimed = _round("t", "REVISE", None, served_model="x")
    repeat = _round("r", "PROCEED", "01C")
    head = HeadFacts("h", 1.0, in_session=[repeat, untimed, original, early_unusable])
    kept, dropped = pairing.original_rounds(head)
    assert [r.run_ref for r in kept] == ["o", "r"] and dropped == 2
    review, why = pairing.in_session_side(HeadFacts("h", 1.0, in_session=[repeat, original]))
    assert (review.run_ref if review else None, why) == ("o", None)


def test_the_plan_critic_row_reads_the_same_filter() -> None:
    row = registration.parse_row(REG_TEXT, "plan_critic")
    assert pairing.require_clean(row) is True
    original = _round("o", "PROCEED", "01A")
    repeat = _round("r", "REVISE", "01B", served_model="sonnet")
    review, why = pairing.in_session_side(
        HeadFacts("h", 1.0, in_session=[repeat, original]), require_clean=pairing.require_clean(row)
    )
    assert (review.run_ref if review else None, why) == ("o", None)
    doc = yaml.safe_load(REG_TEXT)["personas"]
    for name in ("code_reviewer", "decision_scout", "plan_critic"):
        assert "original round" in doc[name]["skip_reason_meaning"]["unstable"]


def test_an_anchor_without_served_model_is_kept() -> None:
    original = _round("o", "PROCEED", "01A", served_model=None)
    same = _round("r1", "PROCEED", "01B", served_model=None)
    other = _round("r2", "REVISE", "01C", served_model="opus")
    result, _, _ = _pair([original, same, other])
    assert result.in_session_run_ref == "o" and result.detail["in_session_dropped"] == 1
    assert result.detail["repeats"] is True and result.detail["variance_changed"] is False


def test_the_review_builders_carry_source_event_id() -> None:
    import dataclasses

    from scripts.personas.dual_run import plan_pairing

    rows = [
        dataclasses.replace(
            _fr("a.py:1"), kind="verdict", verdict="PROCEED", subject_sha="a" * 40, run_ref=ref, source_event_id=event
        )
        for ref, event in (("r1", "01AAA"), ("r2", "01BBB"))
    ]
    got = tool.reviews_by_head(rows, "code_reviewer", "in_session")["a" * 40]
    assert [r.source_event_id for r in got] == ["01AAA", "01BBB"]
    plan = plan_pairing.reviews(rows, "code_reviewer", "in_session", lambda r: r.subject_sha, ("PROCEED", "REVISE"))
    assert [r.source_event_id for r in plan["a" * 40]] == ["01AAA", "01BBB"]


def test_a_dirty_row_is_no_repeat() -> None:
    original = _round("o", "PROCEED", "01A")
    dirty = _round("d", "REVISE", "01B", dirty=True)
    result, _, _ = _pair([original, dirty])
    assert result.detail["repeats"] is False and result.detail["variance_changed"] is False


def test_the_read_back_json_prints_in_session_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.personas.dual_run import records

    monkeypatch.setattr(records, "load_records", lambda *a, **k: records.Records())
    result, pr, ctx = _pair([_round("o", "PROCEED", "01A", served_model="opus"), _round("r", "REVISE", "01B")])
    reg = registration.Registration("code_reviewer", COUNTING, "x", ())
    out = tool.read_back(None, reg, tool.pair_window([pr], ctx), window={}, until=10_000.0, main_resets=[], judge_tree=None)  # type: ignore[arg-type]
    head = out["prs"][0]["heads"][0]
    assert head["in_session_dropped"] == 1 and head["outcome"] != "unstable"
    assert out["variance"]["in_session_dropped_heads"] == 1
