"""Regression guard: every workflow-embedded ops portal --acceptance value must pass
lint_acceptance_command, and terraform-drift.yml must preserve alarm-only structural invariants.

Prevents recurrence of the prose-acceptance defect (T2.24 root cause) for any workflow that
files a rec via scripts.ops_data_portal --file-rec --acceptance.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.checks._scaffolding import _TRANSIENT_INIT_SIGNATURES
from scripts.ops_portal.acceptance_lint import lint_acceptance_command

WORKFLOWS_DIR = Path(".github/workflows")
DRIFT_WORKFLOW = WORKFLOWS_DIR / "terraform-drift.yml"
APPLY_SANDBOX_WORKFLOW = WORKFLOWS_DIR / "terraform-apply-sandbox.yml"
INIT_RETRY_ACTION = Path(".github/actions/terraform-init-retry/action.yml")

_PORTAL_PATTERN = re.compile(r"scripts\.ops_data_portal|\.venv/bin/python\s+-m\s+scripts\.ops_data_portal")
_ACCEPTANCE_DOUBLE = re.compile(r'--acceptance\s+"([^"]+)"')
_ACCEPTANCE_SINGLE = re.compile(r"--acceptance\s+'([^']+)'")


def _extract_acceptance_values(run_block: str) -> list[str]:
    """Return all --acceptance values from a run block that also invokes ops_data_portal."""
    if not _PORTAL_PATTERN.search(run_block):
        return []
    return _ACCEPTANCE_DOUBLE.findall(run_block) + _ACCEPTANCE_SINGLE.findall(run_block)


def _collect_acceptance_values() -> list[tuple[str, str]]:
    """Collect (workflow_filename, acceptance_value) pairs from all workflow files."""
    results: list[tuple[str, str]] = []
    for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        content = wf_path.read_text(encoding="utf-8")
        try:
            doc = yaml.safe_load(content)
        except yaml.YAMLError:
            continue
        if not isinstance(doc, dict):
            continue
        jobs = doc.get("jobs") or {}
        for _job_name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            for step in job.get("steps") or []:
                if not isinstance(step, dict):
                    continue
                run = step.get("run", "")
                if not isinstance(run, str):
                    continue
                for val in _extract_acceptance_values(run):
                    results.append((wf_path.name, val))
    return results


_ACCEPTANCE_CASES = _collect_acceptance_values()


@pytest.mark.parametrize("workflow_name,acceptance_value", _ACCEPTANCE_CASES)
def test_portal_acceptance_passes_lint(workflow_name: str, acceptance_value: str) -> None:
    """Every ops portal --acceptance argument embedded in a workflow must pass lint_acceptance_command."""
    ok, msg = lint_acceptance_command(acceptance_value)
    assert ok, f"{workflow_name}: --acceptance value fails lint_acceptance_command: {acceptance_value!r} -> {msg}"


def _triggers(workflow: Path) -> dict[str, object]:
    """The workflow's trigger mapping.

    PyYAML resolves the bare key `on` to the boolean True (YAML 1.1), so the lookup has to try
    both spellings rather than assuming the string key survives the parse.
    """
    doc = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    on = doc.get("on", doc.get(True))
    assert isinstance(on, dict), f"{workflow.name}: expected a trigger mapping, got {on!r}"
    return on


def test_drift_workflow_cron_is_restored() -> None:
    """Decision 178 clause 4 discharged: the hourly cron is RESTORED now that the personal module's
    retired resources are gone from tfstate, so a drift tick no longer sees the deliberate
    state-vs-code delta. Pins the exact cron so a tick cannot silently move off the :17 slot."""
    on = _triggers(DRIFT_WORKFLOW)
    assert set(on) == {"schedule", "workflow_dispatch"}
    assert on["schedule"] == [{"cron": "17 * * * *"}], f"drift cron must be '17 * * * *', got {on['schedule']!r}"


def test_apply_sandbox_workflow_triggers_are_restored() -> None:
    """Decision 178 clause 4: the push and pull_request triggers are RESTORED -- the push path is the
    routine vehicle for a guard-routed destroy reaching gated-apply (Decision 183 later widened that
    reach to a routed workflow_dispatch as well, so a dispatch no longer skips gated-apply).
    Both restored triggers filter on terraform/personal/** -- a workflows-only PR fires neither."""
    on = _triggers(APPLY_SANDBOX_WORKFLOW)
    assert set(on) == {"push", "pull_request", "workflow_dispatch"}
    push = on["push"]
    assert isinstance(push, dict), f"expected a push trigger mapping, got {push!r}"
    assert push.get("branches") == ["main"], f"push trigger must filter branches: [main], got {push!r}"
    assert push.get("paths") == ["terraform/personal/**"], f"push trigger must filter paths, got {push!r}"
    pull_request = on["pull_request"]
    assert isinstance(pull_request, dict), f"expected a pull_request trigger mapping, got {pull_request!r}"
    assert pull_request.get("paths") == ["terraform/personal/**"], (
        f"pull_request trigger must filter paths, got {pull_request!r}"
    )


def test_drift_workflow_has_no_terraform_apply() -> None:
    """terraform-drift.yml must not contain a terraform apply invocation (alarm-only invariant).

    Comments (lines starting with #) are excluded so documentation mentions of the invariant
    do not trip this guard.
    """
    lines = DRIFT_WORKFLOW.read_text(encoding="utf-8").splitlines()
    non_comment_lines = [ln for ln in lines if not ln.lstrip().startswith("#")]
    non_comment_content = "\n".join(non_comment_lines)
    assert not re.search(r"terraform\s+apply\b", non_comment_content), (
        "ALARM-ONLY violated: terraform apply found in non-comment lines of terraform-drift.yml"
    )


def test_drift_workflow_has_detailed_exitcode() -> None:
    """terraform-drift.yml must use -detailed-exitcode to distinguish drift from no-change."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    assert "-detailed-exitcode" in content, "terraform-drift.yml is missing -detailed-exitcode; drift detection would break"


def test_drift_workflow_has_lock_skip_branch() -> None:
    """terraform-drift.yml must have the lock-acquisition-failure skip branch."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    assert "Error acquiring the state lock" in content, (
        "terraform-drift.yml is missing the lock-acquisition-failure skip branch"
    )


def test_drift_workflow_has_pending_gated_branch() -> None:
    """DEP-11 (T2.47 c2): the Handle-drift step dispatches on the delegate's pending_gated action and
    files the PR-naming rec under the title VP 11's prefix query reads."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^\s+pending_gated\)", content, re.MULTILINE), "missing the pending_gated action dispatch"
    assert "pending_gated_flagged)" in content, "missing the pending_gated_flagged action dispatch"
    assert "Terraform drift check found a pending-gated delta (not out-of-band drift)" in content
    assert "PR #${PENDING_PR}" in content, "the pending_gated rec must name the pending PR"


def test_drift_workflow_names_the_pending_pr_via_authenticated_lookup() -> None:
    """The pending_gated branch must resolve the pending PR via an authenticated gh api
    commits/.../pulls lookup (CARRY-3: GH_TOKEN wired for the read-only lookup)."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    assert "GH_TOKEN" in content, "terraform-drift.yml is missing GH_TOKEN for the pending PR gh api lookup"
    assert re.search(r"commits/\$\{[^}]*\}/pulls", content), (
        "terraform-drift.yml is missing the commits/.../pulls PR-resolution lookup"
    )


def test_drift_workflow_permissions_include_pull_requests_read() -> None:
    """CARRY-3: the drift-detect job's permissions must be widened to allow the read-only PR
    lookup -- contents: read alone does not cover commits/.../pulls."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    doc = yaml.safe_load(content)
    job = doc["jobs"]["drift-detect"]
    assert job["permissions"].get("pull-requests") == "read", (
        "drift-detect job permissions must declare pull-requests: read (CARRY-3)"
    )


def test_drift_workflow_pending_gated_read_precedes_generic_rec() -> None:
    """The pending_gated action dispatch (the ACTION check) precedes the generic pending-codification
    rec filing, so a routed-pending episode never files the generic rec (red on the #1174 order)."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    dispatch_idx = content.index('case "$ACTION" in')
    generic_idx = content.index("Terraform drift check found a pending-codification delta")
    assert dispatch_idx < content.index("pending_gated)") < generic_idx


def test_drift_workflow_out_of_band_red_flips_with_pending_gated() -> None:
    """Decision 190 pt 1 (drift always wins): the out-of-band verdict red-flips through the delegate's
    record builder whether or not pending_gated is present; the green-keeping branch is gone."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    assert "PENDING_GATED_DRIFT" not in content
    assert "ALREADY_FLAGGED" not in content
    assert "PENDING_GATED_PRESENT" not in content
    assert "--red-flip" in content
    assert content.index("--red-flip") > content.index('if [ "$VERDICT" = "pending_codification" ]; then')


def test_drift_workflow_escalation_files_drift_run_url_rec() -> None:
    """The escalated action files a tf_drift rec embedding the drift_run_url written to the record
    (Decision 142 dedup key, Decision 190 pt 5), and the prior-red short-circuit consults the delegate."""
    content = DRIFT_WORKFLOW.read_text(encoding="utf-8")
    start = content.index("escalated)")
    end = content.index("pending_gated)", start)
    branch = content[start:end]
    assert "file_rec" in branch
    assert "${RUN_URL}" in branch
    assert "status.: .green" in branch
    assert "--skip-on-prior-red" in content
    assert content.index("--skip-on-prior-red") < content.index('case "$ACTION" in')


def test_drift_workflow_init_retry_signature_parity() -> None:
    """The drift-detect job must take its init retry from the terraform-init-retry composite, which
    carries every _TRANSIENT_INIT_SIGNATURES entry (pinned by
    test_terraform_init_retry_action_signature_parity), and must not carry an inline init loop.

    Equivalent invariant to the earlier inline grep -qE parity check: the signatures now live only in
    the composite, so the drift side asserts consumption rather than a second copy of the list.
    """
    doc = yaml.safe_load(DRIFT_WORKFLOW.read_text(encoding="utf-8"))
    steps = doc["jobs"]["drift-detect"]["steps"]
    consumers = [s for s in steps if s.get("uses") == "./.github/actions/terraform-init-retry"]
    assert len(consumers) == 1, f"expected exactly one terraform-init-retry step, found {len(consumers)}"
    lines = DRIFT_WORKFLOW.read_text(encoding="utf-8").splitlines()
    inline = [ln for ln in lines if not ln.lstrip().startswith("#") and "terraform init" in ln]
    assert not inline, f"terraform-drift.yml still carries an inline terraform init: {inline}"


def test_terraform_init_retry_action_signature_parity() -> None:
    """.github/actions/terraform-init-retry/action.yml must carry every
    _TRANSIENT_INIT_SIGNATURES entry in its executable grep -qE line, anchored on the
    non-comment line so the enumerating comment above it cannot satisfy the guard.

    This consumer had NO parity test prior to PLAN-ci-provider-mirror-terraform-init-hardening;
    this test adds that coverage.
    """
    lines = INIT_RETRY_ACTION.read_text(encoding="utf-8").splitlines()
    grep_lines = [ln for ln in lines if not ln.lstrip().startswith("#") and "grep -qE" in ln]
    assert len(grep_lines) == 1, f"expected exactly one non-comment grep -qE line, found {len(grep_lines)}"
    retry_line = grep_lines[0]
    missing = [sig for sig in _TRANSIENT_INIT_SIGNATURES if sig not in retry_line]
    assert not missing, (
        f".github/actions/terraform-init-retry/action.yml init-retry grep -qE line is missing signatures: {missing}"
    )


def test_drift_workflow_handle_drift_record_read_fails_loud() -> None:
    """The Handle-drift record read is the guarded rc-preserving capture: only NoSuchKey is treated as
    absent, and any other read error exits 1 before any write (never a skeletal default-green record)."""
    doc = yaml.safe_load(DRIFT_WORKFLOW.read_text(encoding="utf-8"))
    body = next(s["run"] for s in doc["jobs"]["drift-detect"]["steps"] if s.get("name", "").startswith("Handle drift"))
    assert '2>/dev/null || echo "{}"' not in body
    capture = body.index('2>"$RUNNER_TEMP/handle_drift.err") || RC=$?')
    error = body.index("::error::Convergence record read failed (non-NoSuchKey)", capture)
    assert body.index("exit 1", error) < body.index("--skip-on-prior-red")
    assert capture < body.index("aws s3 cp - ")


def _drift_step(key: str, prefix: str) -> dict[str, object]:
    steps = yaml.safe_load(DRIFT_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["drift-detect"]["steps"]
    return next(s for s in steps if str(s.get(key, "")).startswith(prefix))


@pytest.mark.parametrize(
    ("code", "stderr", "plan_ec", "checked"),
    [
        (0, "", "0", True),
        (2, "", "2", True),
        (1, "Error acquiring the state lock", "lock_skip", False),
        (1, "boom", "1", False),
    ],
)
def test_drift_workflow_renders_and_checks_the_plan_on_every_clean_exit(
    code: int, stderr: str, plan_ec: str, checked: bool, tmp_path: Path
) -> None:
    """Exits 0 and 2 render the plan and run both alert steps; a held lock and a failed plan do neither."""
    wrapper, stub = tmp_path / "scripts" / "ci" / "neon_api_key.sh", tmp_path / "bin" / "terraform"
    for path, text in (
        (wrapper, 'shift 2; exec "$@"\n'),
        (stub, f'#!/usr/bin/env bash\n[ "$1" = show ] && echo rendered && exit\necho "{stderr}" >&2\nexit {code}\n'),
    ):
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
    env = {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}", "GITHUB_WORKSPACE": str(tmp_path)}
    env["GITHUB_OUTPUT"] = str(tmp_path / "out")
    done = subprocess.run(["bash", "-e", "-c", str(_drift_step("id", "plan")["run"])], cwd=tmp_path, env=env, timeout=30)
    assert (done.returncode, (tmp_path / "tfplan.json").exists()) == (int(plan_ec == "1"), checked)
    assert (tmp_path / "out").read_text(encoding="utf-8").splitlines()[-1] == f"plan_ec={plan_ec}"
    alert, credentials = _drift_step("id", "unexpected_drift"), _drift_step("name", "Configure AWS credentials for the alert")
    assert alert["run"] == "python3 -m scripts.ci.unexpected_drift terraform/personal/tfplan.json"
    assert (credentials["with"]["aws-profile"], credentials["with"]["output-env-credentials"]) == ("drift-alert", False)
    for step in (alert, credentials):
        assert "!cancelled() && steps.plan.outcome == 'success'" in str(step["if"])
        assert (f"plan_ec == '{plan_ec}'" in str(step["if"])) is checked


def test_drift_workflow_classifies_a_plan_larger_than_one_env_string(tmp_path: Path) -> None:
    """The Handle drift step's own VERDICT= line works on a plan over Linux's 128 KiB cap on one environment string."""
    line = next(ln.strip() for ln in str(_drift_step("name", "Handle drift")["run"]).splitlines() if "VERDICT=$(" in ln)
    plan = tmp_path / "terraform" / "personal" / "tfplan.json"
    plan.parent.mkdir(parents=True)
    plan.write_text(json.dumps({"resource_changes": [{"address": "a" * 200_000}]}), encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(Path.cwd())}
    done = subprocess.run(["bash", "-c", f'{line}\necho "$VERDICT"'], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert (done.returncode, done.stdout.strip()) == (0, "pending_codification"), done.stderr
