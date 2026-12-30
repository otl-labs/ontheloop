"""The read-only code_reviewer dual-run tool over fixture rows, PR lists and git-history stubs (no network, no warehouse)."""

from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import dual_run
from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import count, pairing, records, registration
from scripts.personas.dual_run.judge import Finding, HeadFacts, PrFacts, Review
from scripts.personas.dual_run.judge import judge as judge_fn
from tests.personas.dual_run_fakes import FakeGet, _commit, sha, verdict_run

ROOT = Path(__file__).resolve().parents[2]
PERSONA = "code_reviewer"
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
CALIBRATING_TEXT = REG_TEXT.replace("  code_reviewer:\n    status: closed\n", "  code_reviewer:\n    status: calibrating\n", 1)
BASE = registration.parse_row(REG_TEXT, PERSONA)
COUNTING = BASE.model_copy(update={"status": "counting", "n": 20, "seed_key_sha256": "a" * 64})
START = 100.0


def fnd(file: str = "a.py", line: int | None = 10, severity: str = "High") -> Finding:
    return Finding(file, line, severity, f"{file}:{line}:testing")


def rev(ref: str, verdict: str, findings: tuple[Finding, ...] = (), **over: Any) -> Review:
    fields: dict[str, Any] = {"definition_sha256": "d" * 64, "served_model": "m", "dirty": False, "parsed": True}
    fields.update(over)
    return Review(run_ref=ref, verdict=verdict, findings=findings, **fields)


def head(sha: str, at: float, ins: list[Review] | None = None, act: list[Review] | None = None, **over: Any) -> HeadFacts:
    over.setdefault("actions_created_at", at + 1)
    return HeadFacts(sha=sha, committed_at=at, in_session=ins or [], actions=act or [], **over)


def pr(number: int, heads: list[HeadFacts], **over: Any) -> PrFacts:
    fields: dict[str, Any] = {
        "branch": "claude/x",
        "state": "closed",
        "merged_at": heads[-1].committed_at + 50,
        "closed_at": heads[-1].committed_at + 50,
        "changed_paths": ("scripts/a.py",),
    }
    fields.update(over)
    return PrFacts(number=number, heads=heads, **fields)


def ctx(row: Any = COUNTING, advisory: str = "enabled") -> pairing.Context:
    return pairing.Context(row, ("agent/", "claude/", "ccr-"), lambda _t: advisory)


def agree_head(sha: str, at: float, ref: int = 1, model: str = "m") -> HeadFacts:
    return head(sha, at, [rev(f"is{ref}", "PROCEED")], [rev(f"litellm:gha:{ref}/1/run/1/run", "PROCEED", served_model=model)])


def window(prs: list[PrFacts], row: Any = COUNTING, resets: list[float] | None = None, until: float = 10_000.0) -> count.Reads:
    outcomes = tool.pair_window(prs, ctx(row))
    return count.count_window(outcomes, row, START if row.status == "counting" else None, resets or [], until)


def test_agreement_count_restarts_on_definition_or_model_change() -> None:
    same = [pr(n, [agree_head(f"h{n}", 200.0 * n, ref=n)]) for n in (1, 2, 3)]
    assert window(same).streak == 3
    changed = [pr(n, [agree_head(f"h{n}", 200.0 * n, ref=n, model="m2" if n >= 2 else "m")]) for n in (1, 2, 3)]
    got = window(changed)
    assert got.streak == 2 and len(got.boundaries) == 2
    by_def = [
        pr(
            n,
            [
                head(
                    f"h{n}",
                    200.0 * n,
                    [rev("i", "PROCEED")],
                    [rev(f"litellm:gha:{n}/1/r", "PROCEED", definition_sha256=("e" if n == 3 else "d") * 64)],
                )
            ],
        )
        for n in (1, 2, 3)
    ]
    assert window(by_def).streak == 1


def test_count_breaks_only_when_actions_proceeds_on_an_in_session_revise() -> None:
    high = (fnd(),)
    assert judge_fn(rev("a", "REVISE", high), rev("b", "PROCEED"), COUNTING).outcome == "break"
    assert judge_fn(rev("a", "REVISE", high), rev("b", "REVISE", high), COUNTING).outcome == "agree"
    near = (fnd(line=14),)
    assert judge_fn(rev("a", "REVISE", high), rev("b", "REVISE", near), COUNTING).outcome == "agree"
    under = judge_fn(rev("a", "REVISE", high), rev("b", "PROCEED", (fnd(severity="Medium"),)), COUNTING)
    assert under.outcome == "break" and len(under.under_graded) == 1


def test_nits_and_actions_only_findings_never_break() -> None:
    nit = (fnd(severity="Medium"),)
    assert judge_fn(rev("a", "PROCEED", nit), rev("b", "PROCEED"), COUNTING).outcome == "agree"
    assert judge_fn(rev("a", "PROCEED"), rev("b", "REVISE", (fnd(),)), COUNTING).outcome == "agree"
    only = pr(1, [head("h1", 200, [rev("i", "PROCEED")], [rev("litellm:gha:1/1/r", "REVISE", (fnd(),))])])
    got = window([only])
    assert got.prs[0].mark == "counted" and got.actions_only_revise_share == 1.0


def test_both_revise_on_different_highs_is_divergent_high_not_a_break() -> None:
    result = judge_fn(rev("a", "REVISE", (fnd("a.py", 10),)), rev("b", "REVISE", (fnd("b.py", 10),)), COUNTING)
    assert result.outcome == "divergent_high" and len(result.unmatched_in_session) == 1
    both = pr(1, [head("h1", 200, [rev("i", "REVISE", (fnd("a.py"),))], [rev("litellm:gha:1/1/r", "REVISE", (fnd("b.py"),))])])
    got = window([both])
    assert got.prs[0].mark == "counted" and got.ceilings["divergent_high_share"] == 1.0
    assert got.validity["breached_ceilings"] == ["divergent_high_share"] and got.validity["valid"] is False


def test_a_pr_whose_first_paired_head_breaks_reads_as_a_break() -> None:
    first = head("h1", 200, [rev("i1", "REVISE", (fnd(),))], [rev("litellm:gha:1/1/r", "PROCEED")], is_tip=False)
    last = head("h2", 300, [rev("i2", "PROCEED")], [rev("litellm:gha:2/1/r", "PROCEED")], is_tip=True)
    got = window([pr(1, [first, last])])
    assert got.prs[0].mark == "break" and got.streak == 0


def test_a_pr_with_three_agreeing_heads_adds_one_to_the_streak() -> None:
    heads = [agree_head(f"h{n}", 200.0 + n * 10, ref=n) for n in (1, 2, 3)]
    opened = pr(2, [agree_head("o1", 900, ref=9)], state="open", merged_at=None, closed_at=None)
    got = window([pr(1, heads), opened])
    assert [p.mark for p in got.prs] == ["counted", "pending"] and got.streak == 1


def test_a_pr_with_a_head_before_day_from_is_read_whole() -> None:
    a1, a2, a3 = sha("a1"), sha("a2"), sha("a3")
    commits = [_commit(a1, "2026-11-26T09:00:00Z"), _commit(a2, "2026-11-26T11:00:00Z"), _commit(a3, "2026-11-28T09:00:00Z")]
    runs = [verdict_run(a1, "2026-11-26T10:00:00Z"), verdict_run(a3, "2026-11-26T10:00:00Z")]
    get = FakeGet(commits, tip=a3, verdict_runs=runs)
    index = tool.verdict_run_index(get, "o/r", "2026-11-26", "2026-11-26")
    facts = tool.pr_facts(get, "o/r", 7, {}, {}, index, tool._single(get, "/repos/o/r/pulls/7"))
    assert [h.sha for h in facts.heads] == [a1, a3]
    assert facts.heads[0].actions_created_at == pytest.approx(tool.epoch("2026-11-26T10:00:00Z"))
    assert tool.lookback_day(tool.epoch("2026-11-26T10:00:00Z") or 0) == "2026-11-24"


def _unjudged_pr(number: int, at: float) -> PrFacts:
    revise = head(f"u{number}", at, [rev("i", "REVISE", (fnd(),))], [], is_tip=True)
    return pr(number, [revise], merged_at=at + 5, closed_at=at + 5)


def test_a_pr_whose_revise_head_lost_its_actions_verdict_is_not_counted() -> None:
    got = window([_unjudged_pr(1, 200.0)])
    assert (got.prs[0].mark, got.prs[0].uncounted_reason) == ("uncounted", "unjudged_revise")
    assert got.unjudged_revise_heads[0]["cause"] == "pr_closed_before_verdict" and got.streak == 0


def test_a_break_outranks_an_unjudged_revise_head() -> None:
    lost = head("h1", 200, [rev("i1", "REVISE", (fnd(),))], [], is_tip=False)
    broke = head("h2", 300, [rev("i2", "REVISE", (fnd(),))], [rev("litellm:gha:2/1/r", "PROCEED")], is_tip=True)
    assert window([pr(1, [lost, broke])]).prs[0].mark == "break"


def test_a_head_merged_before_its_verdict_run_resolved_is_pr_closed_before_verdict() -> None:
    runs = [{"created_at": 210.0, "updated_at": 400.0, "conclusion": "success", "event": "workflow_run"}]
    ci = [{"created_at": 201.0, "updated_at": 205.0, "conclusion": "success", "event": "push"}]
    tip = head("h1", 200, [rev("i", "PROCEED")], [], runs=runs, ci_runs=ci, is_tip=True)
    result = pairing.pair_head(pr(1, [tip], merged_at=300.0, closed_at=300.0), tip, ctx())
    assert result.skip_reason == "pr_closed_before_verdict"
    open_pr = pr(1, [tip], state="open", merged_at=None, closed_at=None)
    assert pairing.pair_head(open_pr, tip, ctx()).skip_reason == "not_routed"


def test_a_superseded_revise_head_with_only_successful_runs_reads_cancelled_by_push() -> None:
    runs = [{"created_at": 210.0, "updated_at": 260.0, "conclusion": "success", "event": "workflow_run"}]
    ci = [{"created_at": 201.0, "updated_at": 205.0, "conclusion": "success", "event": "push"}]
    old = head("h1", 200, [rev("i", "REVISE", (fnd(),))], [], runs=runs, ci_runs=ci, is_tip=False)
    new = head("h2", 250, [rev("i2", "PROCEED")], [rev("litellm:gha:2/1/r", "PROCEED")], is_tip=True)
    facts = pr(1, [old, new])
    assert pairing.pair_head(facts, old, ctx()).skip_reason == "cancelled_by_push"
    got = window([facts])
    assert got.ceilings["no_verdict_share"] == 0.5


def test_pairs_need_a_clean_in_session_review_of_the_same_head() -> None:
    act = [rev("litellm:gha:1/1/r", "PROCEED")]
    dirty = head("h1", 200, [rev("i", "PROCEED", dirty=True)], act)
    none = head("h2", 210, [], act)
    broken = head("h3", 220, [rev("i", "PROCEED", parsed=False)], act)
    split = head("h4", 230, [rev("i", "PROCEED"), rev("j", "REVISE", (fnd(),))], act)
    facts = pr(1, [dirty, none, broken, split])
    reasons = [h.skip_reason for h in pairing.pair_pr(facts, ctx())]
    assert reasons == ["no_pair", "no_pair", "in_session_failure", "unstable"]
    two = pr(2, [agree_head("p1", 300, 1), agree_head("p2", 310, 2)])
    assert [h.outcome for h in pairing.pair_pr(two, ctx())] == ["agree", "agree"]
    cross = head(
        "h5",
        240,
        [rev("i", "PROCEED")],
        [rev("litellm:gha:1/1/r", "PROCEED"), rev("litellm:gha:1/2/r", "PROCEED", parsed=False)],
    )
    assert pairing.actions_review(cross).run_ref == "litellm:gha:1/1/r"  # type: ignore[union-attr]


def test_skips_are_typed_and_ceilings_invalidate_the_window() -> None:
    no_lane = pr(13, [agree_head("n1", 200)], branch="feature/y")
    audit = pr(14, [agree_head("n2", 210)], changed_paths=("docs/audit-prompts/AUDIT-x.md",))
    update = head("u1", 220, [], [], update_branch=True)
    assert pairing.pair_pr(no_lane, ctx())[0].skip_reason == "no_in_session_lane"
    assert pairing.pair_pr(audit, ctx())[0].skip_reason == "no_in_session_lane"
    assert pairing.pair_head(pr(5, [update]), update, ctx()).skip_reason == "update_branch"
    off = head("d1", 230, [rev("i", "PROCEED")], [])
    assert pairing.pair_head(pr(6, [off]), off, ctx(advisory="disabled")).skip_reason == "advisory_disabled"
    failed = head("f1", 240, [rev("i", "PROCEED")], [rev("litellm:gha:1/1/r", "PROCEED", parsed=False)])
    assert pairing.pair_head(pr(7, [failed]), failed, ctx()).skip_reason == "actions_failure"
    many = [pr(n, [head(f"x{n}", 200.0 + n, [], [rev(f"litellm:gha:{n}/1/r", "PROCEED")])]) for n in range(1, 4)]
    many.append(pr(9, [agree_head("ok", 500)]))
    got = window(many + [no_lane, audit])
    assert got.ceilings["unpaired_share"] == 0.75 and got.validity["valid"] is False
    assert "unpaired_share" in got.validity["breached_ceilings"]
    assert [p.mark for p in got.prs if p.change_id in ("13", "14")] == ["skipped", "skipped"]


def test_registration_counts_only_after_n_lock() -> None:
    got = window([pr(1, [agree_head("h1", 200)])], row=BASE)
    assert (got.prs[0].mark, got.prs[0].uncounted_reason, got.streak, got.boundaries) == ("uncounted", "calibrating", 0, [])
    early = window([pr(1, [agree_head("h1", 50)])])
    assert (early.prs[0].mark, early.prs[0].uncounted_reason) == ("uncounted", "before_counting_starts")
    mixed = window([pr(1, [agree_head("h1", 50, 1), agree_head("h2", 200, 2)])])
    assert mixed.prs[0].uncounted_reason == "straddle"
    reset = window([pr(1, [agree_head("h1", 200)])], resets=[300.0])
    assert reset.streak == 0 and len(reset.boundaries) == 2


class FakeGit:
    def __init__(
        self, files: dict[tuple[str, str], str], log: dict[str, list[tuple[str, int]]], shallow: bool = False
    ) -> None:
        self.files, self.log, self.shallow, self.calls = files, log, shallow, []

    def __call__(self, *args: str) -> str | None:
        self.calls.append(args)
        if args[:2] == ("rev-parse", "--is-shallow-repository"):
            return "true\n" if self.shallow else "false\n"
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


def test_watched_source_changes_on_main_reset_the_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(count, "selection_at", lambda git, rev, persona: "enabled/high")
    files: dict[tuple[str, str], str] = {}
    for sha_, version, tree in (("c1", "2", "t1"), ("c2", "2", "t1"), ("c3", "3", "t1"), ("c4", "3", "t2")):
        files[(sha_, count.PROJECTION)] = f"PROJECTION_VERSION = {version}\n"
        files[(sha_, count.JUDGE_DIR + "/__tree__")] = tree
        files[(sha_, count.IMPLEMENT)] = count.HEADING + "\nbody\n## Step 8\n"
    files[("c2", count.IMPLEMENT)] = count.HEADING + "\nbody changed\n## Step 8\n"
    log = {"|".join(count.WATCHED): [("c1", 10), ("c2", 20), ("c3", 30), ("c4", 40)]}
    git = FakeGit(files, log)
    assert count.main_resets(git, PERSONA) == [20.0, 30.0, 40.0]
    assert count.subsection_sha(files[("c1", count.IMPLEMENT)]) != count.subsection_sha(files[("c2", count.IMPLEMENT)])
    monkeypatch.setattr(
        count.tier_selection,
        "resolve",
        lambda *a, **k: (_ for _ in ()).throw(count.tier_selection.TierSelectionError("x")),
    )
    monkeypatch.undo()
    assert pairing.advisory_from_text("settings: []", PERSONA) == "enabled"
    row = {"id": "gates.code_reviewer.advisory_runs", "defaults": {"local": "disabled", "cloud": "disabled"}}
    assert pairing.advisory_from_text(yaml.safe_dump({"settings": [row]}), PERSONA) == "disabled"
    row["defaults"] = {"local": "enabled", "cloud": "disabled"}
    assert pairing.advisory_from_text(yaml.safe_dump({"settings": [row]}), PERSONA) == "bad"


def test_window_validity_needs_the_minimum_in_session_revise_pairs() -> None:
    def revise_pr(n: int) -> PrFacts:
        return pr(
            n, [head(f"r{n}", 200.0 + n, [rev("i", "REVISE", (fnd(),))], [rev(f"litellm:gha:{n}/1/r", "REVISE", (fnd(),))])]
        )

    few = window([revise_pr(n) for n in range(1, 5)])
    assert few.validity["valid"] is False and few.validity["in_session_revise_pairs"]["total"] == 4
    enough = window([revise_pr(n) for n in range(1, 6)])
    assert enough.validity["valid"] is True and enough.validity["in_session_revise_pairs"] == {
        "total": 5,
        "seed": 0,
        "non_seed": 5,
    }


def test_run_to_run_variance_flags_heads_whose_verdict_changed() -> None:
    steady = head("s1", 200, [rev("i", "PROCEED")], [rev("litellm:gha:1/1/r", "PROCEED"), rev("litellm:gha:1/2/r", "PROCEED")])
    flip = head(
        "s2", 300, [rev("i", "PROCEED")], [rev("litellm:gha:2/1/r", "PROCEED"), rev("litellm:gha:2/2/r", "REVISE", (fnd(),))]
    )
    flip2 = head(
        "s3", 400, [rev("i", "PROCEED")], [rev("litellm:gha:3/1/r", "REVISE", (fnd(),)), rev("litellm:gha:3/2/r", "PROCEED")]
    )
    one = window([pr(1, [steady]), pr(2, [flip])])
    assert (
        one.variance["heads_with_repeats"] == 2 and one.variance["heads_changed"] == 1 and one.variance["untrusted"] is False
    )
    two = window([pr(1, [flip]), pr(2, [flip2])])
    assert two.variance["heads_changed"] == 2 and two.variance["untrusted"] is True


def test_read_back_lists_every_code_pr_and_prints_the_registration_digest(capsys: pytest.CaptureFixture[str]) -> None:
    git = FakeGit({}, {registration.PATH: [("r1", 50)]})
    git.files[("r1", registration.PATH)] = CALIBRATING_TEXT
    reg = registration.load_registration(git, PERSONA, text=CALIBRATING_TEXT)
    code = pr(1, [agree_head("h1", 200)])
    plan_only = pr(2, [agree_head("h2", 210)], changed_paths=("docs/plans/PLAN-x.yaml",))
    outcomes = tool.pair_window([code, plan_only], ctx(BASE))
    out = tool.read_back(
        git, reg, outcomes, window={"day_from": "a", "day_to": "b"}, until=1000.0, main_resets=[], judge_tree="t"
    )
    assert out["registration_sha256"] == hashlib.sha256(CALIBRATING_TEXT.encode()).hexdigest()
    assert [p["change_id"] for p in out["prs"]] == ["1"] and out["prs"][0]["mark"] == "uncounted"
    assert out["status"] == "calibrating" and out["streak"] == 0 and out["n"] is None and out["undisposed"] == []
    assert set(out) >= {
        "judge_tree_sha",
        "resets",
        "validity",
        "ceilings",
        "unjudged_revise_heads",
        "variance",
        "divergent_high",
    }
    assert dual_run.main(["--persona", PERSONA, "--day-from", "bad", "--day-to", "x"]) == 1
    assert capsys.readouterr().err.startswith("error: ")
    shallow = FakeGit({}, {}, shallow=True)
    with pytest.raises(registration.RegistrationError, match="shallow_clone"):
        registration.load_registration(shallow, PERSONA, text=CALIBRATING_TEXT)


def test_tool_imports_no_writer_and_writes_nothing() -> None:
    package = ROOT / "scripts/personas/dual_run"
    banned = ("ops_data_portal", "ducklake_writer", "telemetry_writer", "file_rec", "update_rec")
    for path in package.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert not any(b in n for n in names for b in banned), path
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "open":
                assert not any(isinstance(a, ast.Constant) and set(str(a.value)) & set("wa+x") for a in node.args[1:]), path
            if isinstance(node, ast.Attribute) and node.attr in ("write_text", "write_bytes", "unlink", "mkdir"):
                raise AssertionError(f"{path} writes via {node.attr}")
        text = path.read_text(encoding="utf-8")
        assert '"POST"' not in text and '"PUT"' not in text and '"PATCH"' not in text and '"DELETE"' not in text, path


def test_implement_command_dispatches_the_trial_head_review() -> None:
    text = (ROOT / ".claude/commands/implement.md").read_text(encoding="utf-8")
    section = count.subsection_sha(text)
    assert section is not None and count.HEADING in text
    body = text.split(count.HEADING, 1)[1].split("\n## ", 1)[0]
    assert "calibrating" in body and "counting" in body and "clean pushed head" in body and "unbriefed" in body
    assert "does not wait for the advisory run" in body and "never acted on" in body
    assert "git fetch origin main" in body and "ignored" in body
    assert "docs/contracts/persona-dual-run.yaml" in body
    assert not re.search(r"(?<!not )\bwait for the (persona-verdict|advisory) (run|check)\b", body)


def test_registration_schema_refuses_counting_without_n_and_seed_key() -> None:
    def edit(**fields: Any) -> str:
        doc = yaml.safe_load(REG_TEXT)
        doc["personas"][PERSONA].update(fields)
        return yaml.safe_dump(doc)

    for bad in (
        {"status": "counting"},
        {"status": "counting", "n": 19, "seed_key_sha256": "a" * 64},
        {"status": "counting", "n": 20, "seed_key_sha256": "xyz"},
        {"status": "weird"},
        {"surprise": 1},
    ):
        with pytest.raises(registration.RegistrationError):
            registration.parse_row(edit(**bad), PERSONA)
    assert registration.parse_row(edit(status="counting", n=20, seed_key_sha256="b" * 64), PERSONA).status == "counting"


def _record(head_sha: str = "1" * 40, subject: str = "verdict") -> dict[str, Any]:
    return {
        "persona": PERSONA, "head_sha": head_sha, "change_id": "9", "in_session_run_ref": "i", "actions_run_ref": "a",
        "subject": subject, "kind": "break", "erring_lane": "actions_miss", "cause_class": "test_gap",
        "deterministic_candidate": False, "check_sketch": "x", "disposed_on": "2026-11-28", "registration_sha256": "0" * 64,
    }  # fmt: skip


def test_modified_or_deleted_records_invalidate_the_window() -> None:
    name = records.record_name("1" * 40, "verdict")
    path = f"audits/dual-run/{PERSONA}/{name}"
    body = yaml.safe_dump(_record())

    class Git(FakeGit):
        def __call__(self, *args: str) -> str | None:
            if args[0] == "log" and "--diff-filter=MDR" in args:
                return "tamper1 500\n"
            if args[0] == "log" and "--diff-filter=A" in args:
                return f"@100\n{path}\n"
            return super().__call__(*args)

    git = Git({(registration.REF, path): body}, {})
    got = records.load_records(git, PERSONA, until=1000.0)
    assert got.tampered == ["tamper1"] and got.names == {name}
    assert records.load_records(git, PERSONA, until=400.0).tampered == []
    assert records.load_records(git, PERSONA, until=1000.0, epoch_time=600.0).tampered == []
    assert records.load_records(git, PERSONA, until=1000.0, epoch_time=600.0).names == set()
    git.files[(registration.REF, path)] = yaml.safe_dump({**_record(), "check_sketch": "x" * 201})
    assert records.load_records(git, PERSONA, until=1000.0).invalid == [name]
    reg = registration.load_registration(
        FakeGit({("r", registration.PATH): REG_TEXT}, {registration.PATH: [("r", 1)]}), PERSONA, text=REG_TEXT
    )
    git.files[(registration.REF, path)] = body
    out = tool.read_back(git, reg, [], window={}, until=1000.0, main_resets=[], judge_tree=None)
    assert out["validity"]["valid"] is False and out["validity"]["records_tampered"] == ["tamper1"]
    broken = registration.Registration(PERSONA, COUNTING, "0" * 64, ())
    disagree = count.PrOutcome(
        "1",
        "closed",
        5.0,
        pairing.pair_pr(
            pr(1, [head("h1", 200, [rev("i", "REVISE", (fnd(),))], [rev("litellm:gha:1/1/r", "PROCEED")])]), ctx()
        ),
    )
    assert tool._disagreements([disagree])[0]["kind"] == "break"
    assert broken.counting_starts is None


def test_committed_registration_and_records_parse() -> None:
    row = registration.parse_row(CALIBRATING_TEXT, PERSONA)
    assert row.status == "calibrating" and row.n is None and row.records_epoch == 0
    assert row.ceilings == {"unpaired_share": 0.30, "no_verdict_share": 0.10, "divergent_high_share": 0.20}
    assert set(row.skip_reasons) >= {"no_pair", "pr_closed_before_verdict", "no_in_session_lane", "update_branch"}
    directory = ROOT / "audits/dual-run" / PERSONA
    assert directory.is_dir()
    for path in directory.glob("*.yaml"):
        record = records.Record.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        assert path.name == records.record_name(record.head_sha, record.subject)


def test_a_late_ending_pr_from_an_older_segment_keeps_the_later_streak() -> None:
    older = pr(1, [agree_head("o1", 200, 1)], merged_at=9000.0, closed_at=9000.0)
    newer = [pr(n, [agree_head(f"n{n}", 400.0 + n, n)]) for n in (2, 3)]
    got = window([older, *newer], resets=[300.0])
    assert got.streak == 2


def test_run_assembles_the_read_back_from_stubbed_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.persona_contracts import findings_read
    from scripts.telemetry_capture import read_route

    git = FakeGit({(registration.REF, registration.PATH): CALIBRATING_TEXT}, {registration.PATH: [("r1", 50)]})
    git.files[("r1", registration.PATH)] = CALIBRATING_TEXT
    monkeypatch.setattr(tool, "make_git", lambda root: git)
    monkeypatch.setattr(tool, "window_pr_numbers", lambda *a: ([], {}, {}, {}))
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda root: 1)
    monkeypatch.setattr(findings_read, "read_actions", lambda *a: ([], []))
    monkeypatch.setattr(findings_read, "read_in_session", lambda *a: [])
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: type("R", (), {"named": None})())
    monkeypatch.setattr(read_route, "content_reader", lambda profile: None)
    out = tool.run(PERSONA, "2026-11-28", "2026-11-28", None)
    assert out["status"] == "calibrating" and out["prs"] == [] and out["streak"] == 0


def test_a_pr_with_an_unreviewed_verdict_head_is_not_counted() -> None:
    unreviewed = head("h1", 200, [], [rev("litellm:gha:1/1/r", "PROCEED")], is_tip=False)
    got = window([pr(1, [unreviewed, agree_head("h2", 300, 2)])])
    assert (got.prs[0].mark, got.prs[0].uncounted_reason) == ("uncounted", "unreviewed_head")
    alone = window([pr(2, [head("h3", 400, [], [rev("litellm:gha:3/1/r", "PROCEED")])])])
    assert alone.prs[0].mark == "skipped"


def test_earliest_run_reads_a_pr_back_to_its_first_head() -> None:
    a1, a3 = sha("a1"), sha("a3")
    runs = [verdict_run(a1, "2026-11-20T10:00:00Z"), verdict_run(a3, "2026-11-28T10:00:00Z")]
    commits = [_commit(a1, "2026-11-20T09:00:00Z"), _commit(a3, "2026-11-28T09:00:00Z")]
    get = FakeGet(commits, tip=a3, verdict_runs=runs)
    index = tool.verdict_run_index(get, "o/r", "2026-11-20", "2026-11-28")
    assert tool.earliest_run(get, "o/r", 7, index) == pytest.approx(tool.epoch("2026-11-20T10:00:00Z"))
    lone = FakeGet([_commit(a1, "2026-11-20T09:00:00Z")], tip=a1)
    assert tool.earliest_run(lone, "o/r", 7, {}) is None


SCOUT_ROW = registration.parse_row(REG_TEXT, "decision_scout")
SCOUT_COUNTING = SCOUT_ROW.model_copy(update={"status": "counting", "n": 20, "seed_key_sha256": "a" * 64})
SCOUT_VERDICTS = ("BLOCK", "NO_FLAGS", "FLAGS_FOUND")


def scout_finding(severity: str, kind: str = "contradiction", anchor: str = "dec:229") -> Finding:
    return Finding("", None, severity, f"{kind}:{anchor}", kind, anchor)


def scout_review(ref: str, verdict: str, *findings: Finding) -> Review:
    return rev(ref, verdict, findings, valid_verdicts=SCOUT_VERDICTS, dirty=None)


def test_decision_scout_count_breaks_only_on_a_missed_high() -> None:
    block = scout_finding("BLOCK")
    missed = judge_fn(scout_review("a", "BLOCK", block), scout_review("b", "NO_FLAGS"), SCOUT_COUNTING)
    assert missed.outcome == "break" and missed.unmatched_in_session == (block,)
    flagged = judge_fn(scout_review("a", "BLOCK", block), scout_review("b", "FLAGS_FOUND"), SCOUT_COUNTING)
    assert flagged.outcome == "break"
    caught = judge_fn(scout_review("a", "BLOCK", block), scout_review("b", "BLOCK", block), SCOUT_COUNTING)
    assert caught.outcome == "agree"
    warn, conflict = scout_finding("WARN"), scout_finding("CONFLICT", "roadmap", "T4.30")
    for finding in (warn, conflict, scout_finding("NOTE"), scout_finding("WARN", "spirit", "Decision 229")):
        assert (
            judge_fn(scout_review("a", "FLAGS_FOUND", finding), scout_review("b", "NO_FLAGS"), SCOUT_COUNTING).outcome
            == "agree"
        )
    only = judge_fn(scout_review("a", "NO_FLAGS"), scout_review("b", "BLOCK", block), SCOUT_COUNTING)
    assert only.outcome == "agree" and only.unmatched_actions == (block,)

    def scout_pr(number: int, ref: Review, cand: Review) -> PrFacts:
        facts = pr(number, [head(f"s{number}", 200.0 + number, [ref], [cand], subject_key=f"k{number}")])
        facts.changed_paths = ("docs/plans/PLAN-x.yaml",)
        return facts

    prs = [
        scout_pr(1, scout_review("i1", "NO_FLAGS"), scout_review("litellm:gha:1/1/r", "NO_FLAGS")),
        scout_pr(2, scout_review("i2", "BLOCK", block), scout_review("litellm:gha:2/1/r", "NO_FLAGS")),
        scout_pr(3, scout_review("i3", "NO_FLAGS"), scout_review("litellm:gha:3/1/r", "NO_FLAGS")),
    ]
    got = window(prs, row=SCOUT_COUNTING)
    assert [p.mark for p in got.prs] == ["counted", "break", "counted"] and got.streak == 1


def test_code_reviewer_outcomes_unchanged_under_the_generic_row() -> None:
    assert (BASE.unit, BASE.subject_key, BASE.verdicts.blocking, BASE.verdicts.clear) == (
        "code_pr",
        "head",
        ["REVISE"],
        ["PROCEED"],
    )
    assert BASE.match_rule == {
        "kind": "file_line",
        "same_file": True,
        "line_tolerance": 5,
        "file_level": "same_file",
    }
    assert BASE.tracked_severities == []
    assert BASE.seed_requirement == {"key": "seed_key_sha256"} and BASE.watched_paths == []
    assert [(s.path, s.heading) for s in BASE.reference_protocol] == [(count.IMPLEMENT, count.HEADING)]
    high = (fnd(),)
    got = judge_fn(rev("a", "REVISE", high), rev("b", "PROCEED", (fnd(severity="Medium"),)), COUNTING)
    assert (got.outcome, len(got.under_graded), got.missed_tracked) == ("break", 1, ())
    assert judge_fn(rev("a", "REVISE", high), rev("b", "REVISE", (fnd("b.py"),)), COUNTING).outcome == "divergent_high"
    prs = [
        pr(1, [agree_head("h1", 200.0, 1)]),
        pr(2, [head("h2", 300.0, [rev("i", "REVISE", high)], [rev("litellm:gha:2/1/r", "PROCEED")])]),
    ]
    marks = window(prs)
    assert [p.mark for p in marks.prs] == ["counted", "break"] and "missed_tracked_share" not in marks.ceilings
    assert set(marks.ceilings) == {"unpaired_share", "no_verdict_share", "divergent_high_share"}
