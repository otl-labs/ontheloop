"""Red/green tests for validate_bootstrap_apply (PLAN-bootstrap-ci-gated-apply, Decision 257): one real-tree node and
one red node per predicate (a) to (j) on synthetic input."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from scripts.checks.ci_guards import validate_bootstrap_apply as v
from scripts.checks.ci_guards import validate_trusted_plan_environment as trusted

Tree = tuple[dict[str, Any] | None, dict[str, str], str, str, str, list[str]]


@pytest.fixture(scope="module")
def tree() -> Tree:
    return v._load_tree()


@pytest.fixture
def wf(tree: Tree) -> dict[str, Any]:
    assert tree[0] is not None
    return copy.deepcopy(tree[0])


def _step(job: dict[str, Any], needle: str) -> int:
    return next(i for i, s in enumerate(job["steps"]) if needle in str(s.get("run", "")) or needle in str(s.get("uses", "")))


def test_real_tree_passes_every_predicate(tree: Tree) -> None:
    assert [x for group in v.run_all(*tree) for x in group] == []


def test_real_tree_runs_a_daily_check(tree: Tree, wf: dict[str, Any]) -> None:
    assert [x for g in (v.check_triggers(wf, tree[5]), v.check_apply_reach(wf)) for x in g] == []
    assert wf["on"]["schedule"] == [{"cron": tree[5][0]}] and len(tree[5]) == 1


def test_a_pull_request_trigger_is_refused(wf: dict[str, Any]) -> None:
    wf["on"]["pull_request"] = {}
    assert any(x.startswith("a:") for x in v.check_triggers(wf))


def test_a_schedule_cron_other_than_the_register_row_is_refused(wf: dict[str, Any], tree: Tree) -> None:
    wf["on"]["schedule"] = [{"cron": "0 0 * * *"}]
    assert any("register" in x for x in v.check_triggers(wf, tree[5]))


def test_a_second_schedule_cron_is_refused(wf: dict[str, Any], tree: Tree) -> None:
    wf["on"]["schedule"].append({"cron": "5 5 * * *"})
    assert any(x.startswith("a:") for x in v.check_triggers(wf, tree[5]))
    assert any("exactly one row" in x for x in v.check_triggers(wf, tree[5] * 2))
    assert any("exactly one row" in x for x in v.check_triggers(wf, []))


def test_a_apply_input_not_boolean_or_not_false_default_is_refused(wf: dict[str, Any], tree: Tree) -> None:
    inputs = wf["on"]["workflow_dispatch"]["inputs"]
    inputs["apply"]["type"] = "string"
    inputs["prove_gate"]["default"] = True
    assert len([x for x in v.check_triggers(wf, tree[5]) if "boolean" in x]) == 2
    inputs["apply"] = {"type": "boolean", "default": 0}
    assert any("input apply" in x for x in v.check_triggers(wf, tree[5]))


def test_k_apply_job_reachable_by_schedule_or_no_input_is_refused(wf: dict[str, Any]) -> None:
    wf["jobs"]["apply"]["if"] = "${{ github.ref == 'refs/heads/main' && needs.preview.outputs.has_changes == 'true' }}"
    assert any(x.startswith("k:") for x in v.check_apply_reach(wf))
    wf["jobs"]["apply"]["if"] = v.APPLY_IF.replace("github.event_name == 'push' ||", "github.event_name == 'schedule' ||")
    assert any(x.startswith("k:") for x in v.check_apply_reach(wf))


def test_k_concurrency_back_at_workflow_level_is_refused(wf: dict[str, Any]) -> None:
    wf["concurrency"] = {"group": v.CONCURRENCY_GROUP, "cancel-in-progress": False}
    assert any("workflow level" in x for x in v.check_apply_reach(wf))
    del wf["concurrency"]
    del wf["jobs"]["apply"]["concurrency"]
    assert any("apply job must carry" in x for x in v.check_apply_reach(wf))


def test_a_extra_dispatch_input_or_path_is_refused(wf: dict[str, Any]) -> None:
    wf["on"]["workflow_dispatch"]["inputs"]["extra"] = {"type": "string"}
    wf["on"]["push"]["paths"].append("docs/**")
    assert len([x for x in v.check_triggers(wf) if x.startswith("a:")]) == 2


def test_b_wrong_environment_missing_main_guard_or_needs_is_refused(wf: dict[str, Any]) -> None:
    wf["jobs"]["apply"]["environment"] = "tf-gated-apply"
    wf["jobs"]["apply"]["if"] = "${{ needs.preview.outputs.has_changes == 'true' }}"
    wf["jobs"]["preview"]["environment"] = {"name": "tf-trusted-plan"}
    del wf["jobs"]["apply"]["needs"]
    assert len([x for x in v.check_jobs(wf) if x.startswith("b:")]) == 4


def test_c_the_apply_role_in_the_preview_job_is_refused(wf: dict[str, Any], tree: Tree) -> None:
    job = wf["jobs"]["preview"]
    job["steps"][_step(job, "configure-aws-credentials")]["with"]["role-to-assume"] = "arn:aws:iam::1:role/bootstrap-apply"
    assert any(x.startswith("c:") for x in v.check_roles(wf, tree[1]))


def test_c_another_workflow_naming_either_role_is_refused(wf: dict[str, Any]) -> None:
    others = {".github/workflows/other.yml": "role-to-assume: arn:aws:iam::1:role/bootstrap-apply\n"}
    assert v.check_roles(wf, others) == ["c: .github/workflows/other.yml names bootstrap-apply"]


def test_d_a_step_before_the_approvals_check_is_refused(wf: dict[str, Any]) -> None:
    steps = wf["jobs"]["apply"]["steps"]
    steps.insert(1, {"run": "echo hi"})
    assert any(x.startswith("d:") for x in v.check_approvals_first(wf))


def test_e_artifact_upload_plan_cat_and_bare_terraform_are_refused(wf: dict[str, Any]) -> None:
    wf["jobs"]["preview"]["steps"].append({"uses": "actions/upload-artifact@" + "0" * 40})
    wf["jobs"]["preview"]["steps"].append({"run": 'cat "$RUNNER_TEMP/plan.json"'})
    wf["jobs"]["preview"]["steps"].append({"run": "terraform -chdir=terraform/bootstrap plan"})
    found = v.check_no_leaks(wf, "")
    assert len(found) == 3 and all(x.startswith("e:") for x in found)
    assert v.check_no_leaks(None, "terraform -chdir=x apply") == ["e: a terraform invocation runs outside quiet_run.sh"]


def test_f_a_job_workflow_ref_on_another_file_is_refused(tree: Tree) -> None:
    hcl = tree[2].replace("terraform-bootstrap-apply.yml@refs/heads/main", "other.yml@refs/heads/main")
    assert any(x.startswith("f:") for x in v.check_hcl(hcl))
    assert any(x.startswith("f:") for x in v.check_hcl(tree[2].replace('"tf-bootstrap-apply"', '"tf-other"')))


def test_g_a_codeowners_line_removed_is_refused(tree: Tree) -> None:
    kept = "\n".join(ln for ln in tree[3].splitlines() if "validate_bootstrap_apply" not in ln)
    assert v.check_codeowners(kept) == ["g: scripts/checks/ci_guards/validate_bootstrap_apply.py is not code-owned"]


def test_h_a_screen_step_after_the_credentials_step_is_refused(wf: dict[str, Any]) -> None:
    job = wf["jobs"]["preview"]
    screen = job["steps"].pop(_step(job, "terraform_bootstrap_apply_gate.py screen"))
    job["steps"].insert(_step(job, "configure-aws-credentials") + 1, screen)
    assert any(x.startswith("h:") for x in v.check_screen_first(wf))
    del wf["jobs"]["apply"]["steps"][_step(wf["jobs"]["apply"], "terraform_bootstrap_apply_gate.py screen")]
    assert len(v.check_screen_first(wf)) == 2


def test_i_a_missing_late_or_unbound_analyzer_step_is_refused(wf: dict[str, Any]) -> None:
    job = wf["jobs"]["preview"]
    assert v.check_analyzer_step(wf) == []
    step = job["steps"].pop(_step(job, "terraform_bootstrap_apply_analyzer.py"))
    assert any(x.startswith("i:") for x in v.check_analyzer_step(wf))
    job["steps"].insert(_step(job, "terraform_bootstrap_apply_gate.py preview") + 1, step)
    assert any(x.startswith("i:") for x in v.check_analyzer_step(wf))
    job["steps"].remove(step)
    job["steps"].insert(_step(job, "terraform_bootstrap_apply_gate.py preview"), step)
    preview = job["steps"][_step(job, "terraform_bootstrap_apply_gate.py preview")]
    preview["run"] = preview["run"].replace("--analyzer-json", "--dropped")
    assert any(x.startswith("i:") for x in v.check_analyzer_step(wf))
    assert any(x.startswith("i:") for x in v.check_analyzer_step(None))


def test_j_an_access_analyzer_call_in_the_apply_job_or_script_is_refused(wf: dict[str, Any]) -> None:
    assert v.check_apply_no_analyzer(wf, "") == []
    wf["jobs"]["apply"]["steps"].append({"run": "aws accessanalyzer validate-policy"})
    assert v.check_apply_no_analyzer(wf, "") == ["j: the apply job and its shell script must never call Access Analyzer"]
    wf["jobs"]["apply"]["steps"].pop()
    assert len(v.check_apply_no_analyzer(wf, "aws access-analyzer check-no-new-access")) == 1


def test_g_the_invariants_file_and_analyzer_scripts_are_code_owned(tree: Tree) -> None:
    kept = "\n".join(ln for ln in tree[3].splitlines() if "iam-invariants" not in ln)
    assert v.check_codeowners(kept) == ["g: config/iam-invariants.json is not code-owned"]
    assert (
        "scripts/ci/terraform_bootstrap_apply_analyzer_select.py" in v.OWNED and "config/iam-invariants.json" in v.PUSH_PATHS
    )


def test_missing_workflow_is_reported_and_other_predicates_tolerate_it() -> None:
    assert v.check_triggers(None) == ["a: terraform-bootstrap-apply.yml is missing"]
    assert v.check_jobs(None) == []


def test_b_an_extra_job_is_refused(wf: dict[str, Any]) -> None:
    wf["jobs"]["extra"] = {"runs-on": "ubuntu-latest", "steps": []}
    assert any("exactly preview and apply" in x for x in v.check_jobs(wf))


def test_f_a_role_trust_not_using_the_shared_refs_local_is_refused(tree: Tree) -> None:
    hcl = tree[2].replace("= local.bootstrap_ci_workflow_refs", "= []", 1)
    assert any("job_workflow_ref" in x for x in v.check_hcl(hcl))


def test_registered_check_passes_on_the_real_tree(capsys: pytest.CaptureFixture[str]) -> None:
    failed: list[str] = []
    v.validate_bootstrap_apply(failed)
    assert failed == [] and "PASS: predicates (a)-(j)" in capsys.readouterr().out


def test_registered_check_reports_violations(monkeypatch: pytest.MonkeyPatch, tree: Tree) -> None:
    wf = copy.deepcopy(tree[0])
    assert wf is not None
    wf["on"]["pull_request"] = {}
    monkeypatch.setattr(v, "_load_tree", lambda: (wf, *tree[1:]))
    failed: list[str] = []
    v.validate_bootstrap_apply(failed)
    assert failed and all(f.startswith("bootstrap-apply: ") for f in failed)


def test_registered_check_fails_closed_when_inputs_are_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> Tree:
        raise OSError("gone")

    monkeypatch.setattr(v, "_load_tree", boom)
    failed: list[str] = []
    v.validate_bootstrap_apply(failed)
    assert failed == ["bootstrap-apply: inputs unreadable, so no predicate ran"]


def test_region_change_still_triggers_bootstrap() -> None:
    from fnmatch import fnmatch

    pinned = "terraform/bootstrap/variables.tf"
    assert any(fnmatch(pinned, glob) for glob in v.PUSH_PATHS)
    assert not any(path.endswith("/aws-region") for path in v.PUSH_PATHS)


def test_push_paths_hold_every_module_the_hcl_screen_imports() -> None:
    from fnmatch import fnmatch

    modules = trusted._closure({"scripts/ci/terraform_hcl_screen.py"}, trusted._repo_reader())
    named = {path for path in modules if not path.endswith("__init__.py")}
    assert len(named) > 1
    assert [path for path in sorted(named) if not any(fnmatch(path, glob) for glob in v.PUSH_PATHS)] == []


def test_preview_step_passes_both_check_mode_flags(wf: dict[str, Any]) -> None:
    job = wf["jobs"]["preview"]
    step = job["steps"][_step(job, "terraform_bootstrap_apply_gate.py preview")]
    run = str(step["run"])
    assert '--apply-input "$APPLY_INPUT"' in run and '--prove-input "$PROVE_INPUT"' in run
    assert step["env"]["APPLY_INPUT"] == "${{ inputs.apply }}" and step["env"]["PROVE_INPUT"] == "${{ inputs.prove_gate }}"
