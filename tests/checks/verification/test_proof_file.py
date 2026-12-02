"""Tests of the dependency-light proof file module (grammar, gated steps, first all-PASS, fix_sha, closing_refusal)."""

from __future__ import annotations

from scripts.checks.verification import proof_file as pf
from tests.fixtures import merge_step_repos as fx
from tests.fixtures import proof_repos as pr


def test_proof_path_grammar_and_gated_steps():
    assert pf.slug_of("docs/plans/proof/demo-1.yaml") == "demo-1"
    for bad in ("docs/plans/proof/Demo.yaml", "docs/plans/proof/a/b.yaml", "docs/plans/proof/x.yml", "docs/plans/PLAN-x.yaml"):
        assert pf.slug_of(bad) is None
    assert pf.proof_rel("a") == "docs/plans/proof/a.yaml"
    plan = {
        "verification_plan": [
            {"step": 1, "after_merge_due_days": 7},
            {"step": 2, "after_merge_due_days": None},
            {"step": 3, "after_merge_due_days": True},
            {"step": 4},
            "junk",
        ]
    }
    assert pf.gated_steps(plan) == [1]
    assert pf.is_proof_gated(plan) and not pf.is_proof_gated({}) and not pf.is_proof_gated(None)
    assert not pf.all_pass(None, [1]) and not pf.all_pass({"rows": "x"}, [1]) and not pf.all_pass({"rows": []}, [])
    assert pf.all_pass({"rows": [{"step": 1, "result": "PASS"}]}, [1])
    assert not pf.all_pass({"rows": [{"step": 1, "result": "FAIL"}]}, [1])
    assert pf.parse("a: [")[0] is None and pf.parse("- 1")[1] == "proof file is not a mapping"


def _proof_merge(tmp_path, monkeypatch, rows_fn=None):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    fx.branch(repo, "work")
    pr.write_proof(repo, build, [pr.row(1, "UNPROVEN")])
    first = pr.commit(repo, "proof 1")
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    second = pr.commit(repo, "proof 2")
    return repo, build, first, second


def test_first_all_pass_and_fix_sha(tmp_path, monkeypatch):
    repo, build, first, second = _proof_merge(tmp_path, monkeypatch)
    assert pf.load_at(repo, "HEAD", "other") == (None, None)
    assert pf.first_all_pass(repo, first, second, pr.SLUG)
    assert not pf.first_all_pass(repo, build, first, pr.SLUG)
    assert not pf.first_all_pass(repo, second, second, pr.SLUG)
    assert pf.fix_sha(second, {pr.PROOF, pr.ROADMAP}, repo) == build
    assert pf.fix_sha(second, {"src.py"}, repo) == second
    assert pf.fix_sha(second, {pr.PROOF, "docs/plans/proof/b.yaml"}, repo) == second
    assert pf.fix_sha(second, None, repo) == second
    assert pf.fix_sha(first, {"docs/plans/proof/nofile.yaml"}, repo) == first


def test_closing_refusal_admits_only_the_first_all_pass_proof_merge(tmp_path, monkeypatch):
    repo, build, first, second = _proof_merge(tmp_path, monkeypatch)
    recs = ["rec-1"]
    assert pf.closing_refusal(recs, second, {pr.PROOF}, repo) == []
    assert pf.closing_refusal(recs, first, {pr.PROOF}, repo) == ["rec-1"]
    assert pf.closing_refusal(recs, build, {"src.py", pr.PLAN}, repo) == ["rec-1"]
    assert pf.closing_refusal(["rec-1", "rec-2"], second, {pr.PROOF}, repo) == ["rec-2"]
    assert pf.closing_refusal(["rec-2"], build, {"src.py"}, repo) == []


def test_closing_refusal_fails_closed_on_an_unreadable_sha_or_plan_or_two_proof_files(tmp_path, monkeypatch):
    repo, build, first, second = _proof_merge(tmp_path, monkeypatch)
    recs = ["rec-1", "rec-2"]
    assert pf.closing_refusal(recs, "f" * 40, {"x.py"}, repo) == recs
    assert pf.closing_refusal(recs, second, {pr.PROOF, "docs/plans/proof/b.yaml"}, repo) == recs
    assert pf.closing_refusal(recs, second, {"docs/plans/proof/b.yaml"}, repo) == recs
    fx.write(repo, "docs/plans/PLAN-bad.yaml", "after_merge_due_days: [\n")
    bad = pr.commit(repo, "bad plan")
    assert pf.closing_refusal(recs, bad, {"x.py"}, repo) == recs
    fx.write(repo, "docs/plans/PLAN-bad.yaml", "- after_merge_due_days\n")
    listy = pr.commit(repo, "list plan")
    assert pf.closing_refusal(recs, listy, {"x.py"}, repo) == recs
    fx.git(repo, "rm", "-q", "docs/plans/PLAN-bad.yaml")
    fx.write(repo, pr.PROOF, "plan: demo\nimplementation_merge: main\nrows: []\n")
    unloadable = pr.commit(repo, "short merge sha")
    assert pf.closing_refusal(recs, unloadable, {pr.PROOF}, repo) == recs
    fx.write(repo, pr.PROOF, "a: [\n")
    broken = pr.commit(repo, "broken proof")
    assert pf.closing_refusal(recs, broken, {pr.PROOF}, repo) == recs
    pr.write_plan(repo, declared=True, gated=False)
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    ungated = pr.commit(repo, "ungated plan")
    assert pf.closing_refusal(recs, ungated, {pr.PROOF}, repo) == recs


def test_closing_refusal_reads_around_odd_plan_paths_and_a_failing_scan(tmp_path, monkeypatch):
    repo, build, first, second = _proof_merge(tmp_path, monkeypatch)
    fx.write(repo, "docs/plans/PLAN-Odd_Name.yaml", "after_merge_due_days: 3\n")
    fx.write(repo, pr.PLAN, "a: [\n")
    broken = pr.commit(repo, "odd path and a plan that does not parse")
    assert pf.closing_refusal(["rec-1"], broken, {pr.PROOF}, repo) == ["rec-1"]
    original = pf._git

    def failing_scan(root, *args):
        result = original(root, *args)
        if args[:1] == ("grep",):
            result.returncode = 2
        return result

    monkeypatch.setattr(pf, "_git", failing_scan)
    assert pf.closing_refusal(["rec-1"], second, {"src.py"}, repo) == ["rec-1"]
