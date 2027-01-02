"""One approval per apply: every plan reaches the apply role behind one approval, after a page that lists it risky first."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.ci_guards import validate_dispatch_gated_apply_topology as topology
from scripts.ci import approval_page
from scripts.ci.convergence_classify import drift_guard_refuses
from tests.ci.approval_page_fixtures import MIXED, change, show, stub_env, write_plan

ROOT = Path(__file__).resolve().parents[2]
ROLE = "agent-platform-github-ci-apply"
PLAN_ROLE = "agent-platform-github-ci-trusted-plan"
SANDBOX, RECONCILE = "terraform-apply-sandbox.yml", "reconcile.yml"


def _workflow(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))


def _step(job: dict[str, Any], step_id: str) -> dict[str, Any]:
    return next(step for step in job["steps"] if step.get("id") == step_id)


def _ids(job: dict[str, Any]) -> list[str]:
    return [str(step.get("id") or step.get("name")) for step in job["steps"]]


def _signs_in(job: dict[str, Any], role: str = ROLE) -> bool:
    return any(str((step.get("with") or {}).get("role-to-assume", "")).endswith(f":role/{role}") for step in job["steps"])


@pytest.mark.parametrize("verdict", ["PASS", "BLOCKED"])
def test_every_change_reaches_the_apply_role_after_one_approval(tmp_path: Path, monkeypatch, verdict: str) -> None:
    """Whatever the guard says, the same one approved job applies, and no other job or check stands between."""
    workflow = _workflow(SANDBOX)
    assert topology.violations(SANDBOX, workflow) == []
    jobs = workflow["jobs"]
    assert [jid for jid, job in jobs.items() if "environment" in job] == ["preview", "gated-apply"]
    assert jobs["preview"]["environment"] == {"name": "tf-trusted-plan", "deployment": False}
    assert [jid for jid, job in jobs.items() if _signs_in(job)] == ["gated-apply"]
    assert [jid for jid, job in jobs.items() if _signs_in(job, PLAN_ROLE)] == ["preview"]
    assert jobs["gated-apply"]["needs"] == ["preview"] and jobs["gated-apply"]["environment"] == "tf-gated-apply"
    order = _ids(jobs["gated-apply"])
    approval, sign_in = (
        "Check the reviewer approval for tf-gated-apply",
        "Configure AWS credentials (OIDC -- apply role, main only)",
    )
    places = [order.index(step) for step in (approval, "order", sign_in, "fetch_plan", "apply")]
    assert places == sorted(places)
    text = json.dumps(jobs)
    assert "subagent-plan-review" not in text and "persona_dispatch_gate" not in text
    assert "terraform plan" not in json.dumps(jobs["gated-apply"])
    for condition in (jobs["preview"]["if"], jobs["gated-apply"]["if"]):
        assert "guard" not in condition and "verdict" not in condition and "routed" not in condition
    # Reconcile applies nothing: its one job names the heal, and that heal is this same workflow.
    reconcile = _workflow(RECONCILE)
    assert topology.violations(RECONCILE, reconcile) == [] and list(reconcile["jobs"]) == ["resolve-target"]
    assert (
        "terraform-apply-sandbox.yml on main with acknowledge_red_commit=${RED}"
        in _step(reconcile["jobs"]["resolve-target"], "heal")["run"]
    )

    # The page the preview job shows is the page the applying job builds again, for either verdict.
    for key, value in stub_env(tmp_path).items():
        monkeypatch.setenv(key, value)
    plan = write_plan(tmp_path, MIXED)
    made = ["--root", str(tmp_path), "--plan-json", str(plan), "--verdict", verdict]
    assert approval_page.main(["show", *made, "--out", str(tmp_path / "page.md")]) == 0
    assert f"Guard verdict: {verdict}" in (tmp_path / "page.md").read_text(encoding="utf-8")
    monkeypatch.setenv("PAGE_SHA256", approval_page.sha256((tmp_path / "page.md").read_bytes()))
    assert approval_page.main(["check", *made]) == 0
    other = "PASS" if verdict == "BLOCKED" else "BLOCKED"
    assert approval_page.main(["check", *made[:-1], other]) == 1


def test_the_approval_page_lists_risky_changes_first(tmp_path: Path) -> None:
    done = show(tmp_path, MIXED, "BLOCKED")
    assert done.returncode == 0, done.stderr
    page = done.stdout
    head, _, details = page.partition("### Details")
    lines = head.splitlines()
    assert lines[0] == "## The plan that waits for approval" and "Guard verdict: BLOCKED" in lines
    risky = lines[lines.index("### Risky changes (7)") + 2 : lines.index("### Other changes (2)") - 1]
    assert risky == [
        "- aws_dynamodb_table.counters (aws_dynamodb_table) [delete,create] -- delete",
        "- aws_iam_role.runner[*] (aws_iam_role) [update] -- access and trust",
        "- aws_s3_bucket_lifecycle_configuration.lake (aws_s3_bucket_lifecycle_configuration) [update] -- storage expiry",
        "- aws_s3_bucket_versioning.lake (aws_s3_bucket_versioning) [update] -- versioning",
        "- aws_s3_bucket_public_access_block.lake (aws_s3_bucket_public_access_block) [update] -- public access",
        "- aws_sns_topic_policy.alerts (aws_sns_topic_policy) [update] -- storage and topic policy",
        "- aws_cloudwatch_event_rule.hourly (aws_cloudwatch_event_rule) [update] -- timer",
    ]
    other = lines[lines.index("### Other changes (2)") + 2 :]
    assert other[:2] == [
        "- aws_lambda_function.worker (aws_lambda_function) [update]",
        "- aws_made_up_thing.new (aws_made_up_thing) [create]",
    ]
    assert "aws_s3_bucket.unchanged" not in head
    for value in ("old-value", "new-value", "secret-key"):
        assert value not in page
    assert details.strip().startswith("```")


def test_a_plan_with_no_risky_change_says_so(tmp_path: Path) -> None:
    page = show(tmp_path, [change("aws_lambda_function.worker", "aws_lambda_function", ["update"])]).stdout
    assert "### Risky changes (0)\n\n- none\n" in page


def test_waiting_runs_are_kept_and_pull_request_runs_stay_apart() -> None:
    sandbox = _workflow("terraform-apply-sandbox.yml")
    assert sandbox["concurrency"]["queue"] == "max" and sandbox["concurrency"]["cancel-in-progress"] is False
    assert (
        "github.run_id" in sandbox["concurrency"]["group"]
        and "|| 'terraform-apply-sandbox'" in sandbox["concurrency"]["group"]
    )
    assert _workflow(RECONCILE)["concurrency"] == {"group": "reconcile", "cancel-in-progress": False}
    for job in ("ducklake-artifacts", "advisory-status"):
        block = sandbox["jobs"][job]["concurrency"]
        assert block == {
            "group": f"terraform-apply-plan-pr-${{{{ github.event.pull_request.number }}}}-{job}",
            "cancel-in-progress": True,
        }
        assert "github.event_name == 'pull_request'" in sandbox["jobs"][job]["if"]


def test_the_plan_is_made_in_the_run_by_the_role_that_can_only_read() -> None:
    preview = _workflow(SANDBOX)["jobs"]["preview"]
    assert preview["permissions"] == {"contents": "read", "id-token": "write", "actions": "read"}
    steps = {step["id"]: step for step in preview["steps"] if "id" in step}
    order = list(steps)
    assert order.index("order") < order.index("screen") < order.index("assume") < order.index("plan")
    assert order.index("plan") < order.index("backstop") < order.index("guard") < order.index("page") < order.index("persist")
    assert order.index("persist") < order.index("digest") < order.index("summary")
    assert steps["order"]["run"] == "python3 -I scripts/ci/approval_page.py order"
    assert steps["screen"]["run"] == "python3 -I scripts/ci/terraform_hcl_screen.py screen --root terraform/personal"
    assert "terraform plan -lock=false -input=false -out=plan.bin" in steps["plan"]["run"]
    assert "scripts/ci/trusted_plan_env.sh" in steps["plan"]["run"] and "scripts/ci/quiet_run.sh" in steps["plan"]["run"]
    assert steps["guard"]["run"] == 'bash scripts/ci/guard_verdict.sh "$RUNNER_TEMP/plan.json" >> "$GITHUB_OUTPUT"'
    assert "scripts/ci/approval_page.py show --root terraform/personal" in steps["page"]["run"]
    assert steps["page"]["env"] == {"VERDICT": "${{ steps.guard.outputs.verdict }}"}
    assert steps["persist"]["env"] == {"KEY": "tfplan/personal/apply/${{ github.run_id }}-${{ github.run_attempt }}.bin"}
    assert "put-object" in steps["persist"]["run"] and "--if-none-match '*'" in steps["persist"]["run"]
    assert steps["summary"]["run"] == 'cat "$RUNNER_TEMP/page.md" >> "$GITHUB_STEP_SUMMARY"'
    assert not any("if" in step for step in preview["steps"]), "every step runs only when all before it passed"
    checkout = preview["steps"][0]
    assert checkout["with"] == {"persist-credentials": False}
    # The pull request's plan run is unchanged: it serves the review and hands nothing to an apply.
    trusted = _workflow("terraform-plan-trusted.yml")
    assert list(trusted[True]) == ["pull_request_target"] and "approval_page" not in json.dumps(trusted["jobs"])
    inputs = _workflow(SANDBOX)[True]["workflow_dispatch"]["inputs"]
    assert list(inputs) == ["acknowledge_red_commit"]


def test_the_plan_role_trusts_the_apply_workflow_on_main_and_nothing_wider() -> None:
    text = (ROOT / "terraform/personal/oidc_trusted_plan_role.tf").read_text(encoding="utf-8")
    listed = text.split("trusted_plan_workflow_refs = [", 1)[1].split("]", 1)[0]
    assert [line.strip().strip('",') for line in listed.strip().splitlines()] == [
        "otl-labs/ontheloop/.github/workflows/terraform-plan-trusted.yml@refs/heads/main",
        "otl-labs/ontheloop/.github/workflows/terraform-apply-sandbox.yml@refs/heads/main",
    ]
    assert "reconcile.yml" not in text


RED = {"status": "red", "drift_detected_at": "2026-01-01T10:00:00Z", "drift_run_url": "https://x"}


@pytest.mark.parametrize(
    ("record", "checked_at", "refuses"),
    [
        (RED, "2026-01-01T11:00:00Z", False),
        (RED, "2026-01-01T09:00:00Z", True),
        (RED, "2026-01-01T10:00:00Z", False),
        (RED, "", True),
        (RED, "yesterday", True),
        ({**RED, "pending_gated": {"routed_at": "2026-01-01T11:00:00Z"}}, "2026-01-01T09:00:00Z", True),
        ({"status": "green"}, "2026-01-01T09:00:00Z", False),
    ],
)
def test_a_drift_red_newer_than_the_precondition_keeps_its_record(
    record: dict[str, Any], checked_at: str, refuses: bool
) -> None:
    assert drift_guard_refuses(0, json.dumps(record), "", checked_at) is refuses


def _precondition(
    tmp_path: Path, record: str | None, event: str = "push", ack: str = "", error: str = ""
) -> tuple[int, dict[str, str]]:
    """The moved script with aws stubbed: `record` is the object's text, None an absent object, `error` any other failure."""
    aws = tmp_path / "bin/aws"
    aws.parent.mkdir(exist_ok=True)
    if record is None:
        body = f'echo "{error or "An error occurred (NoSuchKey)"}" >&2; exit 1'
    else:
        (tmp_path / "record.json").write_text(record, encoding="utf-8")
        body = f'cp "{tmp_path}/record.json" "${{@: -1}}"'
    aws.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    aws.chmod(0o755)
    out = tmp_path / "out.txt"
    out.write_text("", encoding="utf-8")
    env = {**os.environ, "PATH": f"{aws.parent}{os.pathsep}{os.environ['PATH']}", "GITHUB_OUTPUT": str(out), "ACK": ack}
    env.update({"EVENT_NAME": event, "CONVERGENCE_BUCKET": "b", "CONVERGENCE_KEY": "k", "PYTHONPATH": str(ROOT)})
    done = subprocess.run(
        ["bash", str(ROOT / "scripts/ci/convergence_precondition.sh")],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())


RED_RECORD = json.dumps({"status": "red", "commit_sha": "a" * 40})


@pytest.mark.parametrize(
    ("record", "event", "ack", "error", "code", "refused"),
    [
        (None, "push", "", "", 0, "false"),
        (json.dumps({"status": "green", "commit_sha": "a" * 40}), "push", "", "", 0, "false"),
        (RED_RECORD, "push", "", "", 1, "true"),
        (RED_RECORD, "push", "a" * 40, "", 1, "true"),
        (RED_RECORD, "workflow_dispatch", "", "", 1, "true"),
        (RED_RECORD, "workflow_dispatch", "b" * 40, "", 1, "true"),
        (RED_RECORD, "workflow_dispatch", "a" * 40, "", 0, "false"),
        (RED_RECORD, "workflow_dispatch", "rec-12", "", 0, "false"),
        (RED_RECORD, "workflow_dispatch", "rec-12; true", "", 1, "true"),
        ("not json", "push", "", "", 1, "true"),
        (None, "push", "", "AccessDenied", 1, "true"),
    ],
)
def test_the_precondition_refuses_as_it_did(
    tmp_path: Path, record: str | None, event: str, ack: str, error: str, code: int, refused: str
) -> None:
    got, outputs = _precondition(tmp_path, record, event, ack, error)
    assert (got, outputs["refused"]) == (code, refused)
    assert drift_guard_refuses(0, json.dumps(RED), "", outputs["checked_at"]) is False


def test_the_applying_job_refuses_on_red_before_it_fetches_a_plan() -> None:
    job = _workflow("terraform-apply-sandbox.yml")["jobs"]["gated-apply"]
    order = _ids(job)
    assert order.index("precond") < order.index("build_ducklake") < order.index("fetch_plan")
    steps = {step["id"]: step for step in job["steps"] if "id" in step}
    assert steps["precond"]["run"] == "bash scripts/ci/convergence_precondition.sh" and "if" not in steps["precond"]
    assert steps["drift_guard"]["env"] == {"CHECKED_AT": "${{ steps.precond.outputs.checked_at }}"}
    assert steps["record_write"]["with"]["refused"].startswith("${{ steps.precond.outputs.refused == 'true' || ")


def _contract(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / "docs/contracts" / name).read_text(encoding="utf-8"))


def test_the_credential_inventory_names_the_workflows_that_read_the_claude_token() -> None:
    (row,) = [row for row in _contract("account-credential-inventory.yaml")["rows"] if row["id"] == "ANT-04"]
    named = set(row["location"].split("(", 1)[1].split(")", 1)[0].split(", "))
    reads = re.compile(r"secrets\.CLAUDE_CODE_OAUTH_TOKEN|scripts/ci/claude_token\.sh")
    workflows = (ROOT / ".github/workflows").glob("*.yml")
    assert named == {path.stem for path in workflows if reads.search(path.read_text(encoding="utf-8"))}


@pytest.mark.parametrize(
    "record",
    ["docs/contracts/ci-rca-lifecycle.yaml", "ontheloop/agents/source_registry.yaml", "ontheloop/ci_rca/taxonomy.yaml"],
)
def test_no_workflow_files_a_starved_review_and_no_record_says_one_does(record: str) -> None:
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        assert "reconcile_starved" not in path.read_text(encoding="utf-8"), path.name
    assert "file-reconcile-starved-rec" not in (ROOT / record).read_text(encoding="utf-8")


def test_the_operations_contract_says_what_each_job_reads_the_variables_for(tmp_path: Path) -> None:
    contract = _contract("terraform-cc-web-operations.yaml")
    posture = contract["operator_only_break_glass"]["apply_posture"]
    jobs = _workflow(SANDBOX)["jobs"]
    assert "scripts/ci/trusted_plan_env.sh" in posture and "scripts/ci/trusted_plan_env.sh" in json.dumps(jobs["preview"])
    gated = json.dumps(jobs["gated-apply"])
    assert "gated-apply gives terraform no tfvars" in posture and "tfvars" not in gated and "trusted_plan_env" not in gated
    assert "Each job also reads that parameter once for the redaction check of the approval page it builds" in posture
    assert f"gated-apply as {ROLE}: `scripts/ci/trusted_plan_env.sh --scrub-only` gives the check" in posture
    for job, step, mode in (("preview", "page", "show"), ("gated-apply", "same_page", "check")):
        assert f"scripts/ci/approval_page.py {mode} " in _step(jobs[job], step)["run"]
    assert show(tmp_path, MIXED).returncode == 0
    (read,) = (tmp_path / "aws.log").read_text(encoding="utf-8").splitlines()
    assert read.startswith("ssm get-parameter --name /secret/agent-platform-terraform-personal-tfvars ")
    script = (ROOT / "scripts/ci/show_plan_names.sh").read_text(encoding="utf-8")
    assert re.findall(r'trusted_plan_env\.sh" (\S+)', script) == ["--scrub-only"]
    contract.pop("amendment_log")
    assert "guard-BLOCK" not in json.dumps(contract), "the guard's verdict stops no apply"


def test_the_delivery_contract_names_the_key_the_preview_stores() -> None:
    key = _step(_workflow(SANDBOX)["jobs"]["preview"], "persist")["env"]["KEY"]
    key = key.replace("${{ github.run_id }}", "<run id>").replace("${{ github.run_attempt }}", "<run attempt>")
    section = _contract("terraform-personal-cd.yaml")["speculative_plan_and_apply_the_saved_plan"]
    assert f"`{key}`" in section["tfplan_s3_prefix"]


def test_every_known_red_row_names_a_live_record() -> None:
    registry = ROOT / "ontheloop/verification_registry"
    rows = yaml.safe_load((registry / "known_red.yaml").read_text(encoding="utf-8"))["entries"]
    assert [row["check_id"] for row in rows if not (registry / "entries" / f"{row['check_id']}.yaml").is_file()] == []
