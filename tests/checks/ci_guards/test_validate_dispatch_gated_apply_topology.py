"""The one-approval topology guard passes on the real workflows and refuses each way of leaving the shape."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.ci_guards import validate_dispatch_gated_apply_topology as guard

ROOT = Path(__file__).resolve().parents[3]
SANDBOX, RECONCILE = "terraform-apply-sandbox.yml", "reconcile.yml"


def _load(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))


def _step(workflow: dict[str, Any], job: str, step_id: str) -> dict[str, Any]:
    return next(step for step in workflow["jobs"][job]["steps"] if step.get("id") == step_id)


def _move(workflow: dict[str, Any], job: str, step_id: str, before: str) -> None:
    steps = workflow["jobs"][job]["steps"]
    step = _step(workflow, job, step_id)
    steps.remove(step)
    steps.insert(steps.index(_step(workflow, job, before)), step)


def _drop(workflow: dict[str, Any], job: str, step_id: str) -> None:
    workflow["jobs"][job]["steps"].remove(_step(workflow, job, step_id))


def _order(workflow: dict[str, Any]) -> dict[str, Any]:
    return _step(workflow, "gated-apply", "order")


Break = Callable[[dict[str, Any]], Any]

BROKEN: list[tuple[str, str, Break]] = [
    ("(i)", "a guard conjunct", lambda w: w["jobs"]["gated-apply"].update({"if": w["jobs"]["gated-apply"]["if"] + " && x"})),
    ("(i)", "an always() wrapper", lambda w: w["jobs"]["gated-apply"].update({"if": "always()"})),
    ("(i)", "no needs", lambda w: w["jobs"]["gated-apply"].pop("needs")),
    ("(ii)", "no environment", lambda w: w["jobs"]["gated-apply"].pop("environment")),
    ("(ii)", "the mapping form", lambda w: w["jobs"]["gated-apply"].update({"environment": {"name": "tf-gated-apply"}})),
    ("(ii)", "another name", lambda w: w["jobs"]["gated-apply"].update({"environment": "tf-trusted-plan"})),
    ("(ii)", "an expression", lambda w: w["jobs"]["gated-apply"].update({"environment": "${{ vars.ENV }}"})),
    ("(ii)", "the preview behind the approval", lambda w: w["jobs"]["preview"].update({"environment": "tf-gated-apply"})),
    ("(ii)", "a preview with no Environment", lambda w: w["jobs"]["preview"].pop("environment")),
    (
        "(ii)",
        "a preview that records a deployment",
        lambda w: w["jobs"]["preview"].update({"environment": {"name": "tf-trusted-plan"}}),
    ),
    ("(ii)", "a third Environment job", lambda w: w["jobs"]["advisory-status"].update({"environment": "tf-trusted-plan"})),
    (
        "(ii)",
        "a second job with the apply role",
        lambda w: w["jobs"]["advisory-status"]["steps"].append(
            {"uses": "x", "with": {"role-to-assume": "arn:aws:iam::1:role/agent-platform-github-ci-apply"}}
        ),
    ),
    ("(iii)", "a pull request event", lambda w: w["jobs"]["preview"].update({"if": "github.event_name != 'x'"})),
    (
        "(iii)",
        "a preview off main",
        lambda w: w["jobs"]["preview"].update(
            {"if": w["jobs"]["preview"]["if"].replace(" && github.ref == 'refs/heads/main'", "")}
        ),
    ),
    (
        "(iii)",
        "a preview for the dispatcher bot",
        lambda w: w["jobs"]["preview"].update(
            {"if": "(github.event_name != 'pull_request' && github.ref == 'refs/heads/main')"}
        ),
    ),
    ("(iii)", "a sign-in before the screen", lambda w: _move(w, "preview", "assume", "screen")),
    ("(iii)", "a page before the guard", lambda w: _move(w, "preview", "page", "guard")),
    ("(iii)", "no backstop", lambda w: _drop(w, "preview", "backstop")),
    ("(iii)", "a preview that waits for a job", lambda w: w["jobs"]["preview"].update({"needs": ["advisory-status"]})),
    ("(iv)", "another page source", lambda w: _step(w, "preview", "page").update({"run": "echo page_sha256=x"})),
    ("(iv)", "a sign-in before the order check", lambda w: _move(w, "preview", "order", "plan")),
    ("(iv)", "another order check", lambda w: _step(w, "preview", "order").update({"run": "true"})),
    ("(iv)", "no order check before the apply", lambda w: _drop(w, "gated-apply", "order")),
    ("(iv)", "an order check after the sign-in", lambda w: _move(w, "gated-apply", "order", "precond")),
    ("(iv)", "an order check on a re-run only", lambda w: _order(w).update({"if": "github.run_attempt != '1'"})),
    ("(iv)", "an order check that may fail", lambda w: _order(w).update({"continue-on-error": True})),
    ("(iv)", "an order check with no token", lambda w: _order(w).pop("env")),
    ("(iv)", "a key shared by runs", lambda w: _step(w, "preview", "persist")["env"].update({"KEY": "tfplan/personal/x.bin"})),
    ("(iv)", "an output from another step", lambda w: w["jobs"]["preview"]["outputs"].update({"page_sha256": "x"})),
    (
        "(v)",
        "a guarded apply",
        lambda w: _step(w, "gated-apply", "apply").update({"if": "success() && github.event_name == 'push'"}),
    ),
    ("(v)", "an apply that ignores failures", lambda w: _step(w, "gated-apply", "apply").update({"if": "always()"})),
    (
        "(v)",
        "a second apply step",
        lambda w: w["jobs"]["gated-apply"]["steps"].append({"run": "terraform apply -auto-approve"}),
    ),
    ("(v)", "an apply without the plan file", lambda w: _step(w, "gated-apply", "apply").update({"run": "terraform apply"})),
    (
        "(vi)",
        "a plan made behind the approval",
        lambda w: w["jobs"]["gated-apply"]["steps"].insert(3, {"run": "terraform plan -out=plan.bin"}),
    ),
    (
        "(vi)",
        "a plan that takes the state lock",
        lambda w: _step(w, "preview", "plan").update({"run": _step(w, "preview", "plan")["run"].replace("-lock=false ", "")}),
    ),
    ("(vii)", "the page compared after the apply", lambda w: _move(w, "gated-apply", "apply", "same_page")),
    ("(vii)", "the plan compared after the guard", lambda w: _move(w, "gated-apply", "guard", "same_plan")),
    ("(vii)", "no page comparison", lambda w: _drop(w, "gated-apply", "same_page")),
    ("(vii)", "a comparison that may fail", lambda w: _step(w, "gated-apply", "same_plan").update({"if": "always()"})),
    ("(vii)", "another hash", lambda w: _step(w, "gated-apply", "same_plan").update({"env": {"FRESH_PLAN_SHA256": "x"}})),
    (
        "(vii)",
        "a plan that is shown and not compared",
        lambda w: _step(w, "gated-apply", "same_plan").update({"run": "terraform show -json plan.bin > plan.json"}),
    ),
    (
        "(vii)",
        "a comparison whose result is dropped",
        lambda w: _step(w, "gated-apply", "same_plan").update(
            {"run": "true || " + _step(w, "gated-apply", "same_plan")["run"]}
        ),
    ),
    ("(vii)", "another plan object", lambda w: _step(w, "gated-apply", "fetch_plan").update({"env": {"KEY": "x"}})),
    ("(vii)", "a fixed verdict", lambda w: _step(w, "gated-apply", "same_page")["env"].update({"VERDICT": "PASS"})),
    *[
        (
            "(vii)",
            f"{step_id} that continues on error",
            lambda w, step_id=step_id: _step(w, "gated-apply", step_id).update({"continue-on-error": True}),
        )
        for step_id in ("fetch_plan", "same_plan", "guard", "same_page")
    ],
    ("(vii)", "a preview that continues on error", lambda w: w["jobs"]["preview"].update({"continue-on-error": True})),
    (
        "(vii)",
        "a preview step that continues on error",
        lambda w: _step(w, "preview", "guard").update({"continue-on-error": True}),
    ),
    (
        "(vii)",
        "a step between the page comparison and the apply",
        lambda w: w["jobs"]["gated-apply"]["steps"].insert(
            w["jobs"]["gated-apply"]["steps"].index(_step(w, "gated-apply", "apply")), {"run": "cp other plan.bin"}
        ),
    ),
    (
        "(vii)",
        "a page comparison whose result is dropped",
        lambda w: _step(w, "gated-apply", "same_page").update(
            {"run": _step(w, "gated-apply", "same_page")["run"] + " || true"}
        ),
    ),
    (
        "(vii)",
        "a plan comparison whose failure is dropped",
        lambda w: _step(w, "gated-apply", "same_plan").update(
            {"run": _step(w, "gated-apply", "same_plan")["run"] + " || true"}
        ),
    ),
    *[
        (
            "(v)",
            f"a second apply spelled {spelled!r}",
            lambda w, spelled=spelled: w["jobs"]["gated-apply"]["steps"].append({"run": spelled}),
        )
        for spelled in ("terraform -chdir=x apply", "terraform  apply", "terraform \\\n apply")
    ],
    (
        "(vi)",
        "a second plan behind an option",
        lambda w: w["jobs"]["gated-apply"]["steps"].insert(3, {"run": "terraform -chdir=x plan"}),
    ),
    ("(ix)", "a group of its own", lambda w: w["jobs"]["gated-apply"].update({"concurrency": {"group": "x"}})),
    (
        "(viii)",
        "the plan review",
        lambda w: w["jobs"]["gated-apply"]["steps"].insert(5, {"uses": "./.github/actions/subagent-plan-review"}),
    ),
    (
        "(viii)",
        "the persona gate",
        lambda w: w["jobs"]["advisory-status"]["steps"].append({"run": "python3 scripts/ci/persona_dispatch_gate.py"}),
    ),
    ("(ix)", "the default queue", lambda w: w["concurrency"].pop("queue")),
    ("(ix)", "a cancelling group", lambda w: w["concurrency"].update({"cancel-in-progress": True})),
    ("(ix)", "another group", lambda w: w["concurrency"].update({"group": "other"})),
    (
        "(x)",
        "a comparison counted as an infrastructure error",
        lambda w: _step(w, "gated-apply", "record_write")["with"].update(
            {"pre-apply-failure": "${{ steps.apply.outcome == 'skipped' && steps.same_page.outcome == 'failure' }}"}
        ),
    ),
]


def test_the_real_workflows_have_the_one_approval_shape() -> None:
    assert guard.violations(SANDBOX, _load(SANDBOX)) == []
    assert guard.violations(RECONCILE, _load(RECONCILE)) == []
    failed: list[str] = []
    guard.validate_dispatch_gated_apply_topology(failed)
    assert failed == []


@pytest.mark.parametrize(("label", "what", "mutate"), BROKEN, ids=[f"{label} {what}" for label, what, _ in BROKEN])
def test_each_way_of_leaving_the_shape_is_refused(label: str, what: str, mutate: Break) -> None:
    workflow = copy.deepcopy(_load(SANDBOX))
    mutate(workflow)
    found = guard.violations(SANDBOX, workflow)
    assert found and all(label in line for line in found), found


@pytest.mark.parametrize(
    "mutate",
    [
        lambda w: w["jobs"]["resolve-target"].update({"environment": "tf-gated-apply"}),
        lambda w: w["jobs"]["resolve-target"].update({"environment": {"name": "tf-trusted-plan", "deployment": False}}),
        lambda w: w["jobs"]["resolve-target"]["steps"].append(
            {"uses": "x", "with": {"role-to-assume": "arn:aws:iam::1:role/agent-platform-github-ci-apply"}}
        ),
        lambda w: w["jobs"]["resolve-target"]["steps"].append(
            {"uses": "x", "with": {"role-to-assume": "arn:aws:iam::1:role/agent-platform-github-ci-trusted-plan"}}
        ),
        lambda w: w["jobs"]["resolve-target"]["steps"].append({"run": "terraform apply plan.bin"}),
        lambda w: w["jobs"]["resolve-target"]["steps"].append({"uses": "./.github/actions/terraform-init-retry"}),
        lambda w: w["jobs"].update({"apply-reconcile": {"environment": "tf-gated-apply", "steps": []}}),
    ],
)
def test_reconcile_applies_nothing(mutate: Break) -> None:
    workflow = copy.deepcopy(_load(RECONCILE))
    mutate(workflow)
    found = guard.violations(RECONCILE, workflow)
    assert found and all("(xi)" in line for line in found), found


def test_a_missing_job_is_reported() -> None:
    workflow = copy.deepcopy(_load(SANDBOX))
    del workflow["jobs"]["preview"]
    assert guard.violations(SANDBOX, workflow) == [f"{SANDBOX}: preview or gated-apply job missing"]


def test_a_job_that_is_not_a_mapping_is_skipped_in_reconcile() -> None:
    workflow = copy.deepcopy(_load(RECONCILE))
    workflow["jobs"]["stray"] = "text"
    assert guard.violations(RECONCILE, workflow) == []


def test_the_check_reports_each_violation_and_an_unreadable_file(monkeypatch: pytest.MonkeyPatch) -> None:
    failed: list[str] = []
    guard.validate_dispatch_gated_apply_topology(failed)
    assert failed == []
    broken = copy.deepcopy(_load(SANDBOX))
    broken["jobs"]["gated-apply"].pop("environment")
    monkeypatch.setattr(guard, "_load", lambda path: copy.deepcopy(broken))
    guard.validate_dispatch_gated_apply_topology(failed)
    assert failed and all(line.startswith("dispatch-gated-apply-topology: ") for line in failed)

    def unreadable(path: str) -> dict[str, Any]:
        raise OSError("gone")

    failed.clear()
    monkeypatch.setattr(guard, "_load", unreadable)
    guard.validate_dispatch_gated_apply_topology(failed)
    assert failed == [
        f"dispatch-gated-apply-topology: {SANDBOX} does not load",
        f"dispatch-gated-apply-topology: {RECONCILE} does not load",
    ]
