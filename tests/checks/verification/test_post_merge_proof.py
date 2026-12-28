"""Fixture-repo tests of the post-merge proof rules library (the coverage mirror of post_merge_proof.py)."""

from __future__ import annotations

import pytest
import yaml

from scripts.checks.verification import post_merge_proof as pmp
from scripts.checks.verification import proof_file as pf
from tests.fixtures import merge_step_repos as fx
from tests.fixtures import proof_repos as pr

SHA = "a" * 40
SHAPES = pmp.evidence_shapes(fx.REAL_ROOT)


def _proof(rows, impl=SHA, plan=pr.SLUG):
    return {"plan": plan, "implementation_merge": impl, "rows": rows}


def test_declaration_refused_without_proof_for_every_after_merge_step(tmp_path, monkeypatch):
    """AC1: the rows must equal the plan's gated steps (proof-row completeness)."""
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    plan = pr.plan_mapping(declared=True)
    plan["verification_plan"].append({"step": 2, "after_merge": True, "after_merge_due_days": 3})
    missing = pmp.row_errors(plan, _proof([pr.row(1, "PASS", sha=build)], impl=build), None, repo, "HEAD", SHAPES)
    assert any("rows cover steps [1], the plan gates [1, 2]" in e for e in missing)
    extra = _proof([pr.row(1, "PASS", sha=build), pr.row(5, "UNPROVEN")], impl=build)
    assert any("rows cover" in e for e in pmp.row_errors(pr.plan_mapping(declared=True), extra, None, repo, "HEAD", SHAPES))
    dup = _proof([pr.row(1, "PASS", sha=build), pr.row(1, "PASS", sha=build)], impl=build)
    assert any(
        "duplicate row for step 1" in e
        for e in pmp.row_errors(pr.plan_mapping(declared=True), dup, None, repo, "HEAD", SHAPES)
    )
    ok = _proof([pr.row(1, "PASS", sha=build)], impl=build)
    assert pmp.row_errors(pr.plan_mapping(declared=True), ok, None, repo, "HEAD", SHAPES) == []


_ROW_CASES = [
    (pr.row(1, "MAYBE"), "result must be one of"),
    (pr.row(1, "PASS", sha=SHA, rec="rec-9"), "PASS row carries no rec"),
    (pr.row(1, "FAIL", sha=SHA) | {"rec": None}, "needs the open rec"),
    (pr.row(1, "UNPROVEN") | {"rec": "9"}, "rec must look like"),
    (pr.row(1, "PASS", sha=None), "needs sha"),
    (pr.row(1, "PASS", sha="main"), "full 40-hex"),
    (pr.row(1, "PASS", sha=SHA[:7]), "full 40-hex"),
    (pr.row(1, "PASS", sha=SHA) | {"evidence_url": None}, "needs evidence_url"),
    (pr.row(True, "PASS", sha=SHA), "step must be an int"),
    (pr.row(1, "PASS", sha=SHA) | {"at": "2026-12-02T10:00:00"}, "at must be"),
    (pr.row(1, "PASS", sha=SHA) | {"extra": 1}, "unknown key 'extra'"),
    (pr.row(1, "PASS", sha=SHA) | {"sha": 5}, "sha must be a string"),
    ("junk", "not a mapping"),
]


def test_row_shape_refusals():
    for row, needle in _ROW_CASES:
        errors = pmp.shape_errors(_proof([row]), pr.SLUG)
        assert any(needle in e for e in errors), (row, errors)
    assert pmp.shape_errors(_proof([pr.row(1, "PASS", sha=SHA), pr.row(2, "UNPROVEN")]), pr.SLUG) == []


def test_unknown_keys_wrong_types_and_malformed_yaml_refused():
    assert pmp.shape_errors([], pr.SLUG) == ["proof file is not a mapping"]
    assert pf.parse("a: [")[1].startswith("malformed YAML")
    errors = pmp.shape_errors({"plan": "other", "implementation_merge": "main", "rows": "x", "zzz": 1}, pr.SLUG)
    text = " ".join(errors)
    assert "unknown key 'zzz'" in text and "!= the path's slug" in text and "40-hex" in text and "rows must be a list" in text
    assert "missing key 'rows'" in " ".join(pmp.shape_errors({"plan": pr.SLUG, "implementation_merge": SHA}, pr.SLUG))
    loaded, _ = pf.parse(
        'plan: demo\nimplementation_merge: "'
        + SHA
        + '"\nrows:\n  - {step: 1, result: UNPROVEN, rec: rec-9, at: 2026-12-02T10:00:00Z}\n'
    )
    assert any("at must be" in e for e in pmp.shape_errors(loaded, pr.SLUG))


def test_pass_rows_and_implementation_merge_are_immutable(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    plan = pr.plan_mapping(declared=True)
    base = _proof([pr.row(1, "PASS", sha=build)], impl=build)
    same = pmp.row_errors(plan, base, base, repo, "HEAD", SHAPES)
    assert same == []
    changed = _proof([pr.row(1, "PASS", sha=build) | {"at": "2026-12-03T10:00:00Z"}], impl=build)
    assert any("base PASS row changed or deleted" in e for e in pmp.row_errors(plan, changed, base, repo, "HEAD", SHAPES))
    moved = _proof([pr.row(1, "PASS", sha=build)], impl=SHA)
    assert any("implementation_merge changed" in e for e in pmp.row_errors(plan, moved, base, repo, "HEAD", SHAPES))
    promoted = _proof([pr.row(1, "PASS", sha=build)], impl=build)
    unproven = _proof([pr.row(1, "UNPROVEN")], impl=build)
    assert pmp.row_errors(plan, promoted, unproven, repo, "HEAD", SHAPES) == []
    bad_url = _proof([pr.row(1, "PASS", sha=build) | {"evidence_url": "https://example.com/x"}], impl=build)
    assert any("evidence_url does not match" in e for e in pmp.row_errors(plan, bad_url, None, repo, "HEAD", SHAPES))
    stray = _proof([pr.row(1, "PASS", sha=SHA)], impl=build)
    errors = pmp.row_errors(plan, stray, None, repo, "HEAD", SHAPES)
    assert any("does not descend" in e for e in errors) and any("not an ancestor" in e for e in errors)


def test_trailer_rides_only_the_first_all_pass_diff():
    plan = pr.plan_mapping(declared=True)
    none, unproven, passed = None, _proof([pr.row(1, "UNPROVEN")]), _proof([pr.row(1, "PASS", sha=SHA)])
    assert pmp.expected_trailer(plan, none, none) == []
    assert pmp.expected_trailer(plan, none, unproven) == []
    assert pmp.expected_trailer(plan, unproven, passed) == ["rec-1"]
    assert pmp.expected_trailer(plan, none, passed) == ["rec-1"]
    assert pmp.expected_trailer(plan, passed, passed) == []


def test_plan_without_due_days_keeps_todays_trailer():
    plan = pr.plan_mapping(declared=True, gated=False, bundled=["rec-1", "rec-2"])
    assert pmp.expected_trailer(plan, None, None) == ["rec-1", "rec-2"]
    assert pmp.expected_trailer({}, None, None) == []


def test_implementation_merge_must_equal_a_code_carrying_flip(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    plan = pr.plan_mapping(declared=True)
    proof = _proof([pr.row(1, "UNPROVEN")], impl=build)
    assert pmp.implementation_flip(pr.PLAN, repo, "HEAD") == build
    assert pmp.implementation_merge_errors(plan, proof, repo, "HEAD") == []
    wrong = pmp.implementation_merge_errors(plan, _proof([], impl=SHA), repo, "HEAD")
    assert any("!= the plan's flip" in e for e in wrong)
    absent = pmp.implementation_merge_errors(plan, _proof([], plan="nope"), repo, "HEAD")
    assert any("no commit flips" in e for e in absent)
    fx.branch(repo, "closure")
    pr.write_plan(repo, declared=False)
    pr.commit(repo, "revert flip")
    pr.write_plan(repo, declared=True)
    closure = pr.commit(repo, "closure-only flip")
    assert pmp.implementation_flip(pr.PLAN, repo, "HEAD") == closure
    errors = pmp.implementation_merge_errors(plan, _proof([], impl=closure), repo, "HEAD")
    assert any("closure-only" in e for e in errors)
    assert pmp.evidence_shapes(fx.REAL_ROOT)
    with pytest.raises(ValueError, match="unreadable"):
        pmp.evidence_shapes(tmp_path / "nowhere")
    before, after = pr.plan_mapping(declared=True), pr.plan_mapping(declared=True)
    after["verification_plan"][0]["after_merge_due_days"] = 9
    assert pmp.gated_set_change(before, after) == ["step 1 changed after_merge or after_merge_due_days"]
    assert pmp.gated_set_change(before, pr.plan_mapping(declared=True, gated=False)) == ["gated step 1 dropped or renumbered"]
    assert pmp.gated_set_change(pr.plan_mapping(declared=True, gated=False), before) == ["gated step 1 added"]


def test_evidence_shapes_refuse_an_empty_list_and_a_root_flip_reads_its_files(tmp_path, monkeypatch):
    repo, _ = pr.make_built_repo(tmp_path, monkeypatch)
    fx.write(repo, pr.CONTRACT, "evidence_url_shapes: []\n")
    with pytest.raises(ValueError, match="is empty"):
        pmp.evidence_shapes(repo)
    (tmp_path / "root").mkdir()
    root = fx.make_repo(tmp_path / "root")
    fx.git(root, "checkout", "--orphan", "fresh")
    fx.git(root, "rm", "-rf", "-q", ".")
    pr.write_plan(root, declared=True)
    fx.write(root, "src.py", "x\n")
    first = pr.commit(root, "everything in one root commit")
    proof = {"plan": pr.SLUG, "implementation_merge": first, "rows": []}
    assert pmp.implementation_merge_errors(pr.plan_mapping(declared=True), proof, root, "HEAD") == []


def _gated(command, bundled=("rec-1",), gated=True):
    step = {"step": 1, "after_merge": True, "command": command}
    if gated:
        step["after_merge_due_days"] = 7
    return {"bundled_recommendations": list(bundled), "verification_plan": [step]}


def test_circular_steps_flags_only_own_bundled_rec_names():
    assert pmp.circular_steps(_gated("read rec-1 closed")) != []
    assert pmp.circular_steps(_gated("git log --grep 'Resolves: rec-1'")) != []
    assert pmp.circular_steps(_gated("pytest tests/x.py::test_y")) == []
    assert pmp.circular_steps(_gated("read rec-10 closed")) == []
    assert pmp.circular_steps(_gated("read rec-2 closed")) == []
    assert pmp.circular_steps(_gated("read rec-1 closed", gated=False)) == []
    assert pmp.circular_steps(_gated("read rec-1 closed", bundled=())) == []
    assert pmp.circular_steps({"verification_plan": ["junk", {"step": 1, "after_merge_due_days": 3}]}) == []
    assert pmp.circular_steps(_gated("read REC-1 closed")) == []


def test_circular_steps_fails_closed_on_malformed_input():
    bare = _gated("x")
    bare["bundled_recommendations"] = "rec-1"
    assert len(pmp.circular_steps(bare)) == 1
    assert len(pmp.circular_steps(_gated(None))) == 1
    assert len(pmp.circular_steps(_gated(["a"]))) == 1
    null = _gated("read rec-1")
    null["bundled_recommendations"] = None
    assert pmp.circular_steps(null) == []


def test_circular_cli_exit_codes(tmp_path, capsys):
    bad, good = tmp_path / "bad.yaml", tmp_path / "good.yaml"
    bad.write_text(yaml.safe_dump(_gated("read rec-1 closed")), encoding="utf-8")
    good.write_text(yaml.safe_dump(_gated("pytest x")), encoding="utf-8")
    assert pmp.main(["--circular", str(bad)]) == 1
    assert "only at the first all-PASS proof merge" in capsys.readouterr().out
    assert pmp.main(["--circular", str(good)]) == 0
    assert pmp.main(["--circular", str(tmp_path / "missing.yaml")]) == 2
    scalar = tmp_path / "scalar.yaml"
    scalar.write_text("just text\n", encoding="utf-8")
    assert pmp.main(["--circular", str(scalar)]) == 2
    assert pmp.main([]) == 2


def _post_deploy(command, *, step=2, bundled=("rec-1",), **extra):
    row = {"step": step, "phase": "post-deploy", "command": command, **extra}
    return {"bundled_recommendations": list(bundled), "verification_plan": [row]}


def test_own_rec_read_steps_flags_only_new_ungated_post_deploy_reads():
    assert pmp.own_rec_read_steps(_post_deploy("read rec-1 closed"), None) != []
    assert pmp.own_rec_read_steps(_post_deploy("git log --grep 'Resolves.*rec-1'"), None) != []
    two = _post_deploy("read rec-1 closed")
    two["verification_plan"].append({"step": 3, "phase": "post-deploy", "command": "read rec-1 closed"})
    assert len(pmp.own_rec_read_steps(two, None)) == 2
    unchanged = _post_deploy("read rec-1 closed")
    assert pmp.own_rec_read_steps(unchanged, unchanged) == []
    edited = pmp.own_rec_read_steps(_post_deploy("read rec-1 closed now"), unchanged)
    assert edited != [] and "step 2" in edited[0] and "rec-1" in edited[0] and "step_shapes" in edited[0]
    added = unchanged | {
        "verification_plan": unchanged["verification_plan"]
        + [_post_deploy("read rec-1")["verification_plan"][0] | {"step": 3}]
    }
    assert len(pmp.own_rec_read_steps(added, unchanged)) == 1
    pre = {"bundled_recommendations": ["rec-1"], "verification_plan": [{"step": 1, "phase": "pre-deploy", "command": "rec-1"}]}
    assert pmp.own_rec_read_steps(pre, None) == []
    assert pmp.own_rec_read_steps(_post_deploy("read rec-1 closed", after_merge=True, after_merge_due_days=3), None) == []
    assert pmp.own_rec_read_steps(_post_deploy("read rec-1 closed", after_merge_due_days=3), None) == []
    assert pmp.own_rec_read_steps(_post_deploy("read rec-2 closed"), None) == []
    assert pmp.own_rec_read_steps(_post_deploy("read rec-10 closed"), None) == []
    assert pmp.own_rec_read_steps(_post_deploy("read REC-1 closed"), None) == []
    assert pmp.own_rec_read_steps(_post_deploy("read rec-1 closed", bundled=()), None) == []


def test_own_rec_read_steps_fails_closed_on_malformed_input():
    assert pmp.own_rec_read_steps({"bundled_recommendations": "rec-1"}, None) != []
    assert pmp.own_rec_read_steps({"bundled_recommendations": [1]}, None) != []
    bad = {"bundled_recommendations": ["rec-1"], "verification_plan": [{"step": 2, "phase": "post-deploy", "command": 7}]}
    assert "not a string" in pmp.own_rec_read_steps(bad, None)[0]
    assert pmp.own_rec_read_steps({"verification_plan": ["junk", {"step": 1}]}, None) == []
    assert pmp.own_rec_read_steps(None, None) == []


def test_gated_rec_closure_step_has_a_passable_route():
    """rec-5927 acceptance: the prescribed form of a V3 proof-gated plan gives no reader a finding."""
    from scripts.roadmap import vp_evidence
    from scripts.roadmap.plan_document import PlanDocument
    from tests.fixtures.plan_document_helpers import _mutate

    proving = {
        "step": 1, "phase": "post-deploy", "action": "a", "expected": "ok", "fix_if": "f", "hermetic": False,
        "command": "git merge-base --is-ancestor <merge_sha> origin/main && pytest tests/x.py::test_y -q",
        "after_merge": True, "after_merge_reason": "proves the merge", "after_merge_due_days": 3,
    }  # fmt: skip
    data = _mutate(verification_tier="V3", verification_plan=[proving], bundled_recommendations=["rec-1"])
    assert pmp.circular_steps(data) == [] and pmp.own_rec_read_steps(data, None) == []
    doc = PlanDocument.model_validate(data)
    assert vp_evidence.due_days_findings({"p": doc}, (), {f"PLAN-{doc.slug}.yaml"}) == []
    assert vp_evidence.pre_merge_post_deploy_steps(doc) == []
    named = dict(proving, command=proving["command"] + " rec-1")
    message = pmp.circular_steps(dict(data, verification_plan=[named]))[0]
    assert "drop any rec-closed read" in message


def test_parse_plan_text_routes_tab_text_to_the_pure_loader(monkeypatch):
    for text in ("a:\tb", "a: b\t", "a: 1\t# c", "a: [1,\t2]"):
        with pytest.raises(yaml.YAMLError):
            yaml.safe_load(text)
        with pytest.raises(yaml.YAMLError):
            pmp.parse_plan_text(text)
    assert any(_parses(t) for t in ("a:\tb", "a: b\t", "a: 1\t# c", "a: [1,\t2]"))

    def boom(_text):
        raise AssertionError("pure loader used for tab-free text")

    monkeypatch.setattr(yaml, "safe_load", boom)
    assert pmp.parse_plan_text("a: [1, 2]\n") == {"a": [1, 2]}


def test_load_plan_file_reads_a_plan_as_parse_plan_text_does(tmp_path):
    plan = tmp_path / "PLAN-x.yaml"
    plan.write_text("intent: caf\u00e9\nsteps: [1, 2]\n", encoding="utf-8")
    assert pmp.load_plan_file(plan) == {"intent": "caf\u00e9", "steps": [1, 2]}
    plan.write_text("a:\tb", encoding="utf-8")
    with pytest.raises(yaml.YAMLError):
        pmp.load_plan_file(plan)


def _parses(text):
    try:
        pmp.contract_rules.parse_yaml(text)
    except yaml.YAMLError:
        return False
    return True


def test_plan_logs_equal_the_per_path_logs_in_one_git_call(tmp_path, monkeypatch):
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    other, wide, moved = "docs/plans/PLAN-other.yaml", "docs/plans/PLAN-\u00e9t\u00e9.yaml", "docs/plans/PLAN-moved.yaml"
    fx.write(repo, other, "a: 1\n")
    fx.write(repo, wide, "a: 1\n")
    pr.commit(repo, "two plans")
    fx.git(repo, "mv", other, moved)
    pr.commit(repo, "rename a plan")
    fx.branch(repo, "side")
    fx.write(repo, wide, "a: 2\n")
    pr.commit(repo, "side edit")
    fx.git(repo, "checkout", "-q", "main")
    fx.write(repo, pr.PLAN, fx.git(repo, "show", "HEAD:" + pr.PLAN) + "# note\n")
    pr.commit(repo, "main edit")
    fx.git(repo, "merge", "--no-ff", "-q", "-m", "merge side", "side")
    paths = [pr.PLAN, other, moved, wide]
    calls = []
    real = pmp._git
    monkeypatch.setattr(pmp, "_git", lambda root, *a: calls.append(a) or real(root, *a))
    logs = pmp.plan_logs(paths, repo, "HEAD")
    assert len(calls) == 1
    for path in paths:
        want = fx.git(repo, "-c", "core.quotePath=false", "log", "--first-parent", "--format=%H", "HEAD", "--", path).split()
        assert logs[path] == want
    shas = logs[pr.PLAN]
    assert pmp.implementation_flip(pr.PLAN, repo, "HEAD", shas) == pmp.implementation_flip(pr.PLAN, repo, "HEAD")
    monkeypatch.setattr(yaml, "safe_load", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("pure")))
    assert pmp.implementation_flip(pr.PLAN, repo, "HEAD", shas) is not None
    assert pmp.plan_logs(paths, repo, "no-such-ref") is None
    calls.clear()
    assert pmp.plan_logs([], repo, "HEAD") == {} and calls == []
