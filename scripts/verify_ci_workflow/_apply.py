"""VP helper: the apply/reconcile guards for the verify_ci_workflow package."""

from __future__ import annotations

from scripts.verify_ci_workflow._shared import _load


def _check_apply_rca_fallback() -> None:
    """Assert the sandbox apply job self-dispatches ci-rca on a re-run failure.

    PLAN-gated-apply-rca-trigger: ci-rca.yml's workflow_run trigger is not reliably
    re-dispatched on a manual re-run's completion (confirmed gap: run 28379330706,
    gated-apply, run_attempt=2, zero RCA signal). The gated-apply job
    must carry actions: write and a failure-path step that dispatches ci-rca.yml, gated
    on run_attempt so the workflow_run-covered attempt-1 path does not double-fire.
    """
    data = _load(".github/workflows/terraform-apply-sandbox.yml")
    jobs = data.get("jobs", {})

    for job_name in ("gated-apply",):
        job = jobs.get(job_name)
        assert job is not None, f"Job {job_name!r} not found in terraform-apply-sandbox.yml"

        permissions = job.get("permissions", {}) or {}
        assert permissions.get("actions") == "write", (
            f"{job_name} is missing 'actions: write' permission required for the ci-rca self-dispatch step"
        )

        dispatch_step = None
        for step in job.get("steps", []):
            step_if = str(step.get("if", ""))
            step_run = str(step.get("run", ""))
            if "failure()" in step_if and "run_attempt" in step_if and "gh workflow run ci-rca.yml" in step_run:
                dispatch_step = step
                break

        assert dispatch_step is not None, (
            f"{job_name} is missing a failure()-gated, run_attempt-gated step that dispatches ci-rca.yml "
            "via 'gh workflow run ci-rca.yml'"
        )


def _check_terraform_apply_concurrency() -> None:
    """T2.35 hardening: the apply workflow's group is keyed by event -- one per pull request, and one that every
    push and dispatch run shares. reconcile.yml, which applies nothing, stays out of that group.

    Regression this guards against: two applies at once against shared tfstate, or an apply run that is lost (a group
    without the event key or the per-PR key, a cancelling group, or a queue that drops a waiting run).
    """
    apply_data = _load(".github/workflows/terraform-apply-sandbox.yml")
    reconcile_data = _load(".github/workflows/reconcile.yml")

    concurrency = apply_data.get("concurrency") or {}
    group = str(concurrency.get("group", ""))

    assert "pull_request" in group, (
        f"terraform-apply-sandbox.yml concurrency.group is not event-keyed on pull_request: {group!r}"
    )
    assert "format(" in group and "pull_request.number" in group, (
        f"terraform-apply-sandbox.yml concurrency.group is missing a per-PR format key: {group!r}"
    )
    assert "terraform-apply-sandbox" in group, (
        f"terraform-apply-sandbox.yml concurrency.group is missing the shared push/dispatch "
        f"key 'terraform-apply-sandbox': {group!r}"
    )

    assert concurrency.get("cancel-in-progress") is False, (
        f"terraform-apply-sandbox.yml concurrency.cancel-in-progress is not false: {concurrency!r}"
    )
    assert concurrency.get("queue") == "max", (
        f"terraform-apply-sandbox.yml concurrency.queue is not max (a waiting apply run could be dropped): {concurrency!r}"
    )
    reconcile_group = str((reconcile_data.get("concurrency") or {}).get("group", ""))
    assert reconcile_group != "terraform-apply-sandbox", (
        "reconcile.yml holds the apply group, so naming the heal would wait behind the run it is meant to heal"
    )


def _check_recovery_workflow_topology() -> None:
    """reconcile.yml names the heal and applies nothing (Decision 339).

    Asserted over the PARSED workflow: its one job is resolve-target; no job names an Environment or runs terraform;
    and the heal step, run only for an actionable red record, names the acknowledge-and-retry dispatch of
    terraform-apply-sandbox.yml with the red commit the record gave.
    """
    data = _load(".github/workflows/reconcile.yml")
    jobs = data.get("jobs") or {}
    assert list(jobs) == ["resolve-target"], f"reconcile.yml jobs are {sorted(jobs)}, not resolve-target alone"
    job = jobs["resolve-target"]
    assert "environment" not in job, "reconcile.yml's resolve-target names an Environment"
    steps = [step for step in job.get("steps") or [] if isinstance(step, dict)]
    assert not any("terraform " in str(step.get("run", "")) for step in steps), "reconcile.yml runs terraform"
    heal = [step for step in steps if step.get("id") == "heal"]
    assert len(heal) == 1, "reconcile.yml has no single heal step"
    assert heal[0].get("if") == "steps.target.outputs.actionable == 'true'", (
        f"the heal step is not gated on an actionable record: {heal[0].get('if')!r}"
    )
    assert (heal[0].get("env") or {}).get("RED") == "${{ steps.target.outputs.commit_sha }}", (
        "the heal step does not read the red commit the record gave"
    )
    assert "terraform-apply-sandbox.yml on main with acknowledge_red_commit=${RED}" in str(heal[0].get("run", "")), (
        "the heal step does not name the acknowledge-and-retry dispatch"
    )
