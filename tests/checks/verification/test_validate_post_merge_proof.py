"""Coverage mirror of validate_post_merge_proof: registration, file legs, pull-request legs, done invariant and push."""

from __future__ import annotations

import importlib
import subprocess

import pytest
import yaml

from scripts.checks.verification import proof_evidence
from scripts.roadmap import approved_text_github as gh
from tests.fixtures import merge_step_repos as fx
from tests.fixtures import proof_repos as pr


@pytest.fixture(autouse=True)
def _hermetic_evidence(monkeypatch):
    """The evidence read-back never reaches GitHub from these nodes: the getter is stubbed, the token cleared."""
    monkeypatch.delenv(proof_evidence.TOKEN_ENV, raising=False)

    def stub(deadline):
        def get(path):
            raise gh.GitHubError("stubbed: no network in this test file")

        return get

    monkeypatch.setattr(proof_evidence, "default_get", stub)


def _sub(tmp_path, name):
    path = tmp_path / name
    path.mkdir()
    return path


def _mod(name):
    return importlib.import_module("scripts.checks." + name)


def _check():
    return _mod("verification.validate_post_merge_proof")


def _run(repo, changed, base="main", push_base=None):
    failed: list[str] = []
    _check().validate_post_merge_proof(failed, root=repo, base=base, changed=changed, push_base=push_base)
    return failed


def _roadmap(repo, statuses, items=("T-1", "T-2")):
    data = {
        "tier_items": [
            {"id": i, "status": "in_progress", "exit_criteria": [{"id": "c1", "status": statuses.get(i, "open")}]}
            for i in items
        ]
    }
    fx.write(repo, pr.ROADMAP, yaml.safe_dump(data, sort_keys=False))


def _proof_branch(tmp_path, monkeypatch, result="PASS", **plan_extra):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    if plan_extra:
        pr.write_plan(repo, declared=True, **plan_extra)
        pr.commit(repo, "plan extras")
        fx.push_main(repo)
    fx.branch(repo, "proof")
    row = pr.row(1, result, sha=build if result != "UNPROVEN" else None)
    pr.write_proof(repo, build, [row])
    return repo, build


def test_registered_with_contract_evaluator_and_examined(tmp_path, monkeypatch, capsys):
    assert 'name="validate_post_merge_proof"' in (fx.REAL_ROOT / "scripts/checks/verification/_manifest.py").read_text()
    contract = yaml.safe_load((fx.REAL_ROOT / pr.CONTRACT).read_text(encoding="utf-8"))
    assert contract["contract"]["evaluator"]["check"] == "validate_post_merge_proof"
    repo, _ = _proof_branch(tmp_path, monkeypatch)
    pr.commit(repo, "proof\n\nResolves: rec-1")
    assert _run(repo, [pr.PROOF]) == []
    assert "PASS: 1 proof file(s)" in capsys.readouterr().out
    assert _mod("registry").pop_declaration().count == 2


def test_proof_file_deletion_and_off_grammar_paths_refused(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_proof(repo, build, [pr.row(1, "UNPROVEN")])
    pr.commit(repo, "proof on main")
    fx.push_main(repo)
    fx.branch(repo, "work")
    fx.git(repo, "rm", "-q", pr.PROOF)
    fx.write(repo, "docs/plans/proof/Bad.yaml", "x: 1\n")
    pr.commit(repo, "delete and add bad")
    failed = _run(repo, ["docs/plans/proof/Bad.yaml"])
    text = " ".join(failed)
    assert "never deleted or renamed" in text and "off the proof path grammar" in text


def test_proof_diff_touches_only_its_proof_file_and_its_plans_tier_items(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_plan(repo, declared=True, phase="T-1 follow-on", closes_criteria=["T-1:c1"])
    _roadmap(repo, {})
    pr.commit(repo, "roadmap on main")
    fx.push_main(repo)
    fx.branch(repo, "proof")
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    _roadmap(repo, {"T-1": "met"})
    pr.commit(repo, "proof\n\nResolves: rec-1")
    assert _run(repo, [pr.PROOF, pr.ROADMAP]) == []
    _roadmap(repo, {"T-1": "met", "T-2": "met"})
    fx.write(repo, "other.txt", "x\n")
    pr.commit(repo, "outside the walk\n\nResolves: rec-1")
    text = " ".join(_run(repo, [pr.PROOF, pr.ROADMAP, "other.txt"]))
    assert "tier_item T-2 changed outside" in text and "other.txt: a proof PR touches only" in text
    _roadmap(repo, {"T-1": "met"}, items=("T-1",))
    pr.commit(repo, "removed an item\n\nResolves: rec-1")
    assert "tier_item T-2 added or removed" in " ".join(_run(repo, [pr.PROOF, pr.ROADMAP]))
    fx.write(repo, "docs/plans/proof/other.yaml", "a: 1\n")
    pr.commit(repo, "two proofs\n\nResolves: rec-1")
    assert any("one plan's proof" in e or "other.yaml" in e for e in _run(repo, [pr.PROOF, "docs/plans/proof/other.yaml"]))
    repo2, _ = _proof_branch(_sub(tmp_path, "two"), monkeypatch)
    pr.commit(repo2, "no trailer")
    assert any("Resolves trailers [] != expected ['rec-1']" in e for e in _run(repo2, [pr.PROOF]))
    repo3, _ = _proof_branch(_sub(tmp_path, "three"), monkeypatch, result="UNPROVEN")
    pr.commit(repo3, "unproven\n\nResolves: rec-1")
    assert any("!= expected []" in e for e in _run(repo3, [pr.PROOF]))


def test_proof_for_missing_ungated_or_undeclared_plan_refused(tmp_path, monkeypatch):
    repo, build = _proof_branch(_sub(tmp_path, "a"), monkeypatch)
    fx.write(repo, "docs/plans/proof/ghost.yaml", pr.proof_text(build, [pr.row(1, "UNPROVEN")], plan="ghost"))
    pr.commit(repo, "ghost")
    assert any("missing or unparseable" in e for e in _run(repo, ["docs/plans/proof/ghost.yaml"]))
    ungated, ubuild = pr.make_built_repo(_sub(tmp_path, "b"), monkeypatch, gated=False)
    fx.branch(ungated, "proof")
    pr.write_proof(ungated, ubuild, [pr.row(1, "PASS", sha=ubuild)])
    pr.commit(ungated, "ungated proof")
    assert any("not proof-gated" in e for e in _run(ungated, [pr.PROOF]))
    undeclared = fx.make_repo(_sub(tmp_path, "c"))
    fx.write(undeclared, pr.CONTRACT, (fx.REAL_ROOT / pr.CONTRACT).read_text(encoding="utf-8"))
    pr.write_plan(undeclared, declared=False)
    pr.commit(undeclared, "base")
    fx.push_main(undeclared)
    fx.branch(undeclared, "proof")
    pr.write_plan(undeclared, declared=True)
    fx.write(undeclared, "src.py", "x\n")
    pr.write_proof(undeclared, "b" * 40, [pr.row(1, "UNPROVEN")])
    pr.commit(undeclared, "declare and prove together")
    assert any("not declared at the base" in e for e in _run(undeclared, [pr.PROOF, pr.PLAN]))
    fx.write(undeclared, pr.PROOF, "a: [\n")
    pr.commit(undeclared, "broken proof")
    assert any("malformed YAML" in e for e in _run(undeclared, [pr.PROOF], push_base="x"))


def test_gated_set_change_on_a_declared_plan_refused_and_its_proof_revalidated(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_proof(repo, build, [pr.row(1, "UNPROVEN")])
    pr.commit(repo, "proof on main")
    fx.push_main(repo)
    fx.branch(repo, "amend")
    plan = pr.plan_mapping(declared=True)
    plan["verification_plan"].append({"step": 2, "after_merge": True, "after_merge_due_days": 3})
    fx.write(repo, pr.PLAN, yaml.safe_dump(plan, sort_keys=False))
    pr.commit(repo, "add a gated step")
    text = " ".join(_run(repo, [pr.PLAN]))
    assert "gated step 2 added" in text and "rows cover steps [1], the plan gates [1, 2]" in text


def test_unreadable_shapes_and_a_deleted_declared_plan_fail_closed(tmp_path, monkeypatch):
    repo, build = _proof_branch(tmp_path, monkeypatch)
    fx.write(repo, pr.CONTRACT, "evidence_url_shapes: nope\n")
    pr.commit(repo, "break the shape list")
    assert any("evidence_url_shapes unreadable" in e for e in _run(repo, [pr.PROOF]))
    fx.git(repo, "rm", "-q", pr.PLAN)
    pr.commit(repo, "delete the plan")
    assert any("never deleted" in e for e in _run(repo, [pr.PROOF]))


def test_done_invariant_refuses_walk_met_before_all_pass_proof(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_plan(repo, declared=True, closes_criteria=["T-1:c1"])
    _roadmap(repo, {})
    pr.commit(repo, "main")
    fx.push_main(repo)
    fx.branch(repo, "walk")
    _roadmap(repo, {"T-1": "met"})
    data = yaml.safe_load((repo / pr.ROADMAP).read_text(encoding="utf-8"))
    data["tier_items"][0]["status"] = "complete"
    data["tier_items"][1]["exit_criteria"][0].update(status="rehomed", met_by=pr.SLUG)
    fx.write(repo, pr.ROADMAP, yaml.safe_dump(data, sort_keys=False))
    pr.commit(repo, "walk ahead of proof")
    text = " ".join(_run(repo, [pr.ROADMAP]))
    assert "criterion T-1:c1 reads met before" in text and "T-2:c1 reads rehomed" in text
    assert "tier_item T-1 reads complete" in text and "remedy:" in text
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    _roadmap(repo, {"T-1": "met"})
    pr.commit(repo, "proof\n\nResolves: rec-1")
    assert _run(repo, [pr.ROADMAP, pr.PROOF]) == []


def test_done_invariant_ignores_criteria_met_earlier_or_by_another_plan(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_plan(repo, declared=True, closes_criteria=["T-1:c1"])
    data = {
        "tier_items": [
            {
                "id": "T-1",
                "status": "in_progress",
                "exit_criteria": [{"id": "c1", "status": "open"}, {"id": "c2", "status": "met", "met_by": "other-plan"}],
            }
        ]
    }
    fx.write(repo, pr.ROADMAP, yaml.safe_dump(data, sort_keys=False))
    pr.commit(repo, "roadmap")
    assert _run(repo, [pr.ROADMAP], base="HEAD") == []
    early = fx.make_repo(_sub(tmp_path, "early"))
    pr.write_plan(early, declared=True, closes_criteria=["T-1:c1"])
    pr.commit(early, "plan flipped before the contract existed")
    fx.write(early, pr.CONTRACT, (fx.REAL_ROOT / pr.CONTRACT).read_text(encoding="utf-8"))
    data["tier_items"][0]["exit_criteria"][0]["status"] = "met"
    fx.write(early, pr.ROADMAP, yaml.safe_dump(data, sort_keys=False))
    pr.commit(early, "contract and a walk already landed")
    assert _run(early, [pr.ROADMAP], base="HEAD") == []
    broken = fx.make_repo(_sub(tmp_path, "x"))
    pr.write_plan(broken, declared=True)
    fx.write(broken, "docs/plans/note.txt", "x\n")
    pr.commit(broken, "plan without contract")
    assert any("first-add commit does not resolve" in e for e in _run(broken, ["docs/plans/note.txt"], base="HEAD"))


def test_done_invariant_fails_closed_on_an_unresolvable_anchor(tmp_path, monkeypatch):
    repo = fx.make_repo(tmp_path)
    fx.clear_ci_env(monkeypatch)
    pr.write_plan(repo, declared=True)
    pr.commit(repo, "gated and declared, no contract")
    failed = _run(repo, [pr.PLAN], base="HEAD")
    assert any("does not resolve" in e for e in failed)
    ungated = fx.make_repo(_sub(tmp_path, "u"))
    pr.write_plan(ungated, declared=True, gated=False)
    pr.commit(ungated, "no gated plan")
    assert _run(ungated, [pr.PLAN], base="HEAD") == []


def test_push_context_range_with_build_and_proof_merges_passes(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_proof(repo, build, [pr.row(1, "UNPROVEN")])
    pr.commit(repo, "proof 1")
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    fx.write(repo, "other.txt", "x\n")
    pr.commit(repo, "proof 2 and another file")
    failed = _run(repo, [pr.PROOF, "other.txt", pr.PLAN, "src.py"], base="HEAD~3", push_base="HEAD~3")
    assert failed == []
    declaration = _mod("registry").pop_declaration()
    assert declaration.kind == "examined" and declaration.count >= 1


def test_unreadable_inputs_fail_closed(tmp_path, monkeypatch):
    repo, build = _proof_branch(_sub(tmp_path, "a"), monkeypatch)
    fx.write(repo, "docs/plans/PLAN-broken.yaml", "a: [\n")
    fx.write(repo, "docs/plans/proof/broken.yaml", pr.proof_text(build, [pr.row(1, "UNPROVEN")], plan="broken"))
    pr.commit(repo, "plan that does not parse")
    assert any("missing or unparseable" in e for e in _run(repo, ["docs/plans/proof/broken.yaml"]))
    fx.git(repo, "rm", "-q", pr.PROOF)
    pr.commit(repo, "proof listed but gone")
    assert any("unreadable" in e for e in _run(repo, [pr.PROOF]))
    walk, wbuild = pr.make_built_repo(_sub(tmp_path, "b"), monkeypatch)
    fx.branch(walk, "walk")
    pr.write_proof(walk, wbuild, [pr.row(1, "PASS", sha=wbuild)])
    fx.write(walk, pr.ROADMAP, yaml.safe_dump({"tier_items": "nope"}))
    pr.commit(walk, "roadmap that is not a list\n\nResolves: rec-1")
    assert any("unreadable at the base or HEAD" in e for e in _run(walk, [pr.PROOF, pr.ROADMAP], base="main"))
    fx.git(walk, "rm", "-q", pr.ROADMAP)
    pr.commit(walk, "roadmap removed\n\nResolves: rec-1")
    assert any("unreadable at the base or HEAD" in e for e in _run(walk, [pr.PROOF, pr.ROADMAP], base="main"))
    junk = {"tier_items": [{"id": "T-1", "exit_criteria": ["junk", {"id": "c1", "status": "open"}]}]}
    gated, _ = pr.make_built_repo(_sub(tmp_path, "c"), monkeypatch)
    fx.write(gated, pr.ROADMAP, yaml.safe_dump(junk))
    pr.commit(gated, "junk criterion")
    assert _run(gated, [pr.ROADMAP], base="HEAD") == []


def _circular_branch(tmp_path, monkeypatch, command):
    repo, _ = pr.make_built_repo(tmp_path, monkeypatch)
    fx.branch(repo, "amend")
    plan = pr.plan_mapping(declared=True)
    plan["verification_plan"][0]["command"] = command
    fx.write(repo, pr.PLAN, yaml.safe_dump(plan, sort_keys=False))
    pr.commit(repo, "amend step")
    return repo


def test_gated_step_reading_own_bundled_rec_closed_fails(tmp_path, monkeypatch):
    repo = _circular_branch(tmp_path, monkeypatch, "bin/venv-python read_status rec-1 closed")
    text = " ".join(_run(repo, [pr.PLAN]))
    assert pr.PLAN in text and "step 1" in text and "rec-1" in text
    assert "only at the first all-PASS proof merge" in text
    assert "drop any rec-closed read" in text
    ok = _circular_branch(_sub(tmp_path, "ok"), monkeypatch, "pytest tests/test_x.py::test_y")
    assert _run(ok, [pr.PLAN]) == []


def test_gated_step_grepping_own_resolves_trailer_fails(tmp_path, monkeypatch):
    repo = _circular_branch(tmp_path, monkeypatch, "git log --grep 'Resolves.*rec-1' origin/main")
    assert any("rec-1" in e and "step 1" in e for e in _run(repo, [pr.PLAN]))
    contract = yaml.safe_load((fx.REAL_ROOT / pr.CONTRACT).read_text(encoding="utf-8"))
    assert "validate_post_merge_proof" in contract["authoring"]


def test_unchanged_circular_plan_is_not_examined(tmp_path, monkeypatch):
    repo = _circular_branch(tmp_path, monkeypatch, "bin/venv-python read_status rec-1 closed")
    assert _run(repo, []) == []


def _own_rec_read_plan(extra=None):
    plan = pr.plan_mapping(declared=True, **(extra or {}))
    plan["verification_plan"][0]["command"] = "pytest tests/test_x.py::test_y"
    plan["verification_plan"].append(
        {"step": 2, "phase": "post-deploy", "command": "bin/venv-python read_status rec-1 closed"}
    )
    return plan


def test_changed_plan_adding_an_own_rec_read_step_fails(tmp_path, monkeypatch):
    repo, _ = pr.make_built_repo(tmp_path, monkeypatch)
    fx.branch(repo, "amend")
    fx.write(repo, pr.PLAN, yaml.safe_dump(_own_rec_read_plan(), sort_keys=False))
    pr.commit(repo, "add an own-rec read")
    text = " ".join(_run(repo, [pr.PLAN]))
    assert pr.PLAN in text and "step 2" in text and "rec-1" in text
    assert _run(repo, []) == []


def test_changed_plan_with_unchanged_own_rec_read_step_passes(tmp_path, monkeypatch):
    repo, _ = pr.make_built_repo(tmp_path, monkeypatch)
    plan = _own_rec_read_plan()
    fx.write(repo, pr.PLAN, yaml.safe_dump(plan, sort_keys=False))
    pr.commit(repo, "plan with an own-rec read")
    fx.push_main(repo)
    fx.branch(repo, "flip")
    plan["scope"] = plan["scope"] + [{"file": "extra.py"}]
    fx.write(repo, pr.PLAN, yaml.safe_dump(plan, sort_keys=False))
    pr.commit(repo, "change another field")
    assert not [e for e in _run(repo, [pr.PLAN]) if "step 2" in e]


def test_done_invariant_reads_all_flips_in_one_git_log_without_pure_yaml(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pmp = _mod("verification.post_merge_proof")
    proof_file = _mod("verification.proof_file")
    check = _check()
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    pr.commit(repo, "proof")
    base = check._done_invariant(repo, "HEAD")
    calls = []
    real = pmp._git
    monkeypatch.setattr(pmp, "_git", lambda root, *a: calls.append(a) or real(root, *a))
    parsed = proof_file.parse((repo / pr.PROOF).read_text(encoding="utf-8"))[0]
    monkeypatch.setattr(proof_file, "parse", lambda _text: (parsed, None))

    def boom(*_a, **_k):
        raise AssertionError("pure loader used")

    monkeypatch.setattr(yaml, "safe_load", boom)
    assert check._done_invariant(repo, "HEAD") == base
    assert len([c for c in calls if c[0] == "log" or "log" in c[:4]]) == 1


def _proven_plans(repo, slugs):
    """Merge a plan per slug, flip them all in one build commit and record an all-PASS proof for each."""
    for declared in (False, True):
        for slug in slugs:
            text = yaml.safe_dump(pr.plan_mapping(declared=declared) | {"slug": slug}, sort_keys=False)
            fx.write(repo, fx.plan_rel(slug), text)
        build = pr.commit(repo, f"declared {declared}")
    for slug in slugs:
        fx.write(repo, f"docs/plans/proof/{slug}.yaml", pr.proof_text(build, [pr.row(1, "PASS", sha=build)], plan=slug))
    pr.commit(repo, "proofs")


def test_git_process_count_does_not_grow_with_gated_plans(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    calls: list[list[str]] = []
    real = subprocess.run

    def run(args, **kwargs):
        calls.append(args)
        return real(args, **kwargs)

    def counted(slugs):
        _proven_plans(repo, slugs)
        calls.clear()
        with monkeypatch.context() as patched:
            patched.setattr(subprocess, "run", run)
            outcome = _check()._done_invariant(repo, "HEAD")
        return outcome, list(calls)

    # "demo" stays unfinished, so history is read in both runs and the folder asked for is visible.
    outcome, few = counted(["second"])
    assert outcome == ([], 2)
    assert [args[args.index("--") + 1 :] for args in few if "--first-parent" in args] == [["docs/plans"]]
    outcome, many = counted(["third", "fourth", "fifth"])
    assert outcome == ([], 5)
    assert many == few


@pytest.mark.parametrize("change", ["removed", "undone", "unreadable", "not-utf8"])
def test_a_proof_removed_or_undone_puts_its_plan_back_under_the_invariant(tmp_path, monkeypatch, change):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    pr.write_plan(repo, declared=True, closes_criteria=["T-1:c1"])
    _roadmap(repo, {"T-1": "met"})
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    pr.commit(repo, "proven")
    assert _check()._done_invariant(repo, "HEAD") == ([], 1)
    if change == "removed":
        (repo / pr.PROOF).unlink()
    elif change == "undone":
        pr.write_proof(repo, build, [pr.row(1, "FAIL", sha=build)])
    elif change == "unreadable":
        fx.write(repo, pr.PROOF, "rows: [")
    else:
        (repo / pr.PROOF).write_bytes(b"\xff\xfe")
    errors, count = _check()._done_invariant(repo, "HEAD")
    assert count == 1
    assert "demo: criterion T-1:c1 reads met before its proof file is all-PASS" in errors


def test_a_pass_row_citing_its_own_branch_commit_is_refused_before_merge(tmp_path, monkeypatch):
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    fx.branch(repo, "proof")
    fx.write(repo, "note.txt", "x\n")
    own = pr.commit(repo, "own branch commit")
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=own)])
    pr.commit(repo, "proof\n\nResolves: rec-1")
    text = " ".join(_run(repo, [pr.PROOF]))
    assert "sha is not an ancestor of the diff base main" in text
    assert "fetch and update origin/main" in text and "never the proof PR's own commit" in text
    assert "squash merge drops" in text
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=build)])
    pr.commit(repo, "cite the build commit\n\nResolves: rec-1")
    assert _run(repo, [pr.PROOF]) == []
    fx.git(repo, "checkout", "-q", "main")
    fx.write(repo, "later.txt", "x\n")
    later = pr.commit(repo, "later main commit")
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=later)])
    pr.commit(repo, "proof on main")
    assert _run(repo, [pr.PROOF], base="HEAD~2", push_base="HEAD~2") == []
    pr.write_proof(repo, build, [pr.row(1, "PASS", sha=own)])
    pr.commit(repo, "orphan row on main")
    assert any("sha is not an ancestor of HEAD" in e for e in _run(repo, [pr.PROOF], base="HEAD~1", push_base="HEAD~1"))


def _run_body(sha, conclusion="success", repo="otl-labs/ontheloop"):
    return {"repository": {"full_name": repo}, "head_sha": sha, "status": "completed", "conclusion": conclusion}


def test_a_pass_row_whose_evidence_run_did_not_succeed_is_refused(tmp_path, monkeypatch):
    repo, build = _proof_branch(tmp_path, monkeypatch)
    pr.commit(repo, "proof\n\nResolves: rec-1")
    reads: list[str] = []
    body = {"value": _run_body(build, "failure")}

    def serve(deadline):
        def get(path):
            reads.append(path)
            return body["value"]

        return get

    monkeypatch.setattr(proof_evidence, "default_get", serve)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    text = " ".join(_run(repo, [pr.PROOF]))
    assert "conclusion is 'failure'" in text and reads == ["repos/otl-labs/ontheloop/actions/runs/123456"]
    body["value"] = _run_body(build)
    assert _run(repo, [pr.PROOF]) == []
    body["value"] = _run_body(build, repo="other/repo")
    assert "another repository" in " ".join(_run(repo, [pr.PROOF]))
    fx.git(repo, "checkout", "-q", "main")
    fx.git(repo, "merge", "-q", "--ff-only", "proof")
    fx.branch(repo, "again")
    reads.clear()
    body["value"] = _run_body(build, "failure")
    assert _run(repo, [pr.PROOF], base="main") == [] and reads == []


def test_an_unresolvable_implementation_merge_refuses_the_row(tmp_path, monkeypatch):
    repo, build = _proof_branch(tmp_path, monkeypatch)
    pr.commit(repo, "proof\n\nResolves: rec-1")
    monkeypatch.setattr(proof_evidence, "merge_committed_at", lambda root, sha: None)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    assert any("has no commit time" in line for line in _run(repo, [pr.PROOF]))
# timing trial, never merged
