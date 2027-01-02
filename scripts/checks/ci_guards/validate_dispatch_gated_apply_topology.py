"""One-approval apply topology guard for terraform-apply-sandbox.yml and reconcile.yml (Decision 339).

terraform-apply-sandbox.yml has one job that makes the plan and shows its approval page with a role that can only read,
and one job that applies behind the tf-gated-apply Environment. Nothing else may apply, nothing else may plan, and no
check's verdict may choose who applies. reconcile.yml applies nothing. Every condition is compared whole with its one
accepted text, so another spelling is refused, not read. Invariants:

  (i)    the applying job needs the preview job and its `if` is exactly the accepted text: no guard, review or event
         conjunct decides whether it runs
  (ii)   the applying job declares environment: tf-gated-apply in plain form, and it is the workflow's only job that
         signs in with the apply role; the preview job is the only other job that names an Environment
  (iii)  the preview job's `if` is exactly the accepted text (not the dispatcher bot, no pull request, main only), it
         signs in after the screen, and it never signs in with the apply role
  (iv)   both jobs run approval_page.py order on no condition before they sign in; the preview job's page step runs
         approval_page.py show, its plan is stored under a key of the run attempt, and the job outputs the applying job
         reads come from the digest, page and persist steps
  (v)    the applying job has exactly one step that runs terraform apply, in any spelling: step `apply`, `if: success()`,
         applying plan.bin
  (vi)   exactly one step of the workflow runs terraform plan: the preview job's `plan`, without the state lock
  (vii)  the two comparisons with the page (same_plan, same_page) and the guard each run on `if: success()`, read the
         preview job's outputs, and stand next to each other before the apply: fetch_plan, same_plan, guard, same_page,
         apply. Each comparison's script is compared whole, and no step of that chain or of the preview job, and neither
         job, may continue on error
  (viii) no step uses the plan review action or the persona dispatch gate
  (ix)   the workflow's concurrency block is the shared group for apply runs with cancel-in-progress false and queue max,
         and neither apply job declares a group of its own
  (x)    the record write's pre-apply-failure names only the closed allow-list, never a comparison or the guard
  (xi)   reconcile.yml names no Environment, signs in with neither the apply role nor the plan role, and runs no terraform

Loads the workflows via scripts.verify_ci_workflow._load. Filesystem-only: no subprocess, no network.
"""

from __future__ import annotations

import re
from typing import Any

from scripts.checks import _common, registry
from scripts.verify_ci_workflow import _load

_PREFIX = "dispatch-gated-apply-topology"
_ENVIRONMENT = "tf-gated-apply"
_PREVIEW_ENVIRONMENT = {"name": "tf-trusted-plan", "deployment": False}
_APPLY_ROLE = "role/agent-platform-github-ci-apply"
_PLAN_ROLE = "role/agent-platform-github-ci-trusted-plan"
_NOT_THE_DISPATCHER = "(github.event_name != 'workflow_dispatch' || github.actor != 'otl-workflow-dispatcher[bot]')"
_GROUP = (
    "${{ github.event_name == 'pull_request' && format('terraform-apply-plan-pr-{0}-{1}', "
    "github.event.pull_request.number, github.run_id) || 'terraform-apply-sandbox' }}"
)
_ALLOW_LIST = frozenset({"artifact_sha", "tfvars", "tf_init", "build_ducklake", "fetch_plan"})
_ORDER = ("fetch_plan", "same_plan", "guard", "same_page", "apply")
_PREVIEW_ORDER = ("screen", "assume", "plan", "show", "backstop", "guard", "page", "persist", "digest", "summary")
_ORDER_STEP = {
    "id": "order",
    "env": {"GH_TOKEN": "${{ github.token }}"},
    "run": "python3 -I scripts/ci/approval_page.py order",
}
_PLAN_KEY = "tfplan/personal/apply/${{ github.run_id }}-${{ github.run_attempt }}.bin"
_SAME_PLAN_RUN = (
    'python3 "$GITHUB_WORKSPACE/scripts/ci/verify_plan_sha256.py" --label SHOWN_PLAN --plan plan.bin'
    " && terraform show -json plan.bin > plan.json"
)
_SAME_PAGE_RUN = (
    'python3 -I scripts/ci/approval_page.py check --root "$WORKDIR" --plan-json "$WORKDIR/plan.json" --verdict "$VERDICT"'
)
# The subcommand after any global options, across line continuations.
_BETWEEN = r"(?:\s|\\\n)+(?:-\S+(?:\s|\\\n)+)*"
_RUNS_APPLY = re.compile(rf"\bterraform{_BETWEEN}apply\b")
_RUNS_PLAN = re.compile(rf"\bterraform{_BETWEEN}plan\b")
_FORBIDDEN_USES = ("subagent-plan-review",)
_FORBIDDEN_RUN = ("persona_dispatch_gate", "review.sh")

APPLY_WORKFLOW = "terraform-apply-sandbox.yml"
RECONCILE_WORKFLOW = "reconcile.yml"
PREVIEW, APPLYING = "preview", "gated-apply"
APPLY_IF = f"{_NOT_THE_DISPATCHER} && needs.{PREVIEW}.result == 'success'"
PREVIEW_IF = f"{_NOT_THE_DISPATCHER} && (github.event_name != 'pull_request' && github.ref == 'refs/heads/main')"
PREVIEW_OUTPUTS = {
    "plan_sha256": "${{ steps.digest.outputs.sha256 }}",
    "page_sha256": "${{ steps.page.outputs.page_sha256 }}",
    "plan_key": "${{ steps.persist.outputs.key }}",
}


def _steps(job: Any) -> list[dict[str, Any]]:
    steps = job.get("steps") if isinstance(job, dict) else None
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


def _only(steps: list[dict[str, Any]], step_id: str) -> dict[str, Any]:
    """The one step carrying `step_id`, else an empty step, so a missing or repeated id fails its invariant."""
    matches = [step for step in steps if step.get("id") == step_id]
    return matches[0] if len(matches) == 1 else {}


def _text(step: dict[str, Any]) -> str:
    return f"{step.get('run', '')} {step.get('uses', '')} {step.get('with', '')} {step.get('env', '')}"


def _jobs(workflow: dict[str, Any]) -> dict[str, Any]:
    jobs = workflow.get("jobs")
    return jobs if isinstance(jobs, dict) else {}


def _signs_in(job: Any, role: str) -> bool:
    return any(role in str((step.get("with") or {}).get("role-to-assume", "")) for step in _steps(job))


def _refuses_first(steps: list[dict[str, Any]]) -> bool:
    """The order step, whole and in its one accepted text, stands before every sign-in of the job."""
    order = _only(steps, "order")
    before = steps[: steps.index(order)] if order else steps
    accepted = {key: value for key, value in order.items() if key != "name"} == _ORDER_STEP
    return accepted and not any("role-to-assume" in (step.get("with") or {}) for step in before)


def _in_order(steps: list[dict[str, Any]], wanted: tuple[str, ...]) -> bool:
    ids = [step.get("id") for step in steps]
    places = [ids.index(step_id) if ids.count(step_id) == 1 else -1 for step_id in wanted]
    return -1 not in places and places == sorted(places)


def _adjacent(steps: list[dict[str, Any]], wanted: tuple[str, ...]) -> bool:
    ids = [step.get("id") for step in steps]
    return any(tuple(ids[start : start + len(wanted)]) == wanted for start in range(len(ids)))


def reconcile_violations(workflow: dict[str, Any]) -> list[str]:
    """Reconcile names the heal and applies nothing."""
    jobs = _jobs(workflow)
    out = []
    for jid, job in jobs.items():
        if not isinstance(job, dict):
            continue
        if "environment" in job:
            out.append(f"{RECONCILE_WORKFLOW}: (xi) {jid} names an Environment")
        if _signs_in(job, _APPLY_ROLE) or _signs_in(job, _PLAN_ROLE):
            out.append(f"{RECONCILE_WORKFLOW}: (xi) {jid} signs in with the apply role or the plan role")
        if any("terraform " in str(step.get("run", "")) or "terraform" in str(step.get("uses", "")) for step in _steps(job)):
            out.append(f"{RECONCILE_WORKFLOW}: (xi) {jid} runs terraform")
    return out


def violations(name: str, workflow: dict[str, Any]) -> list[str]:
    """The labels of every invariant `workflow` breaks; empty when it has the one-approval shape."""
    if name == RECONCILE_WORKFLOW:
        return reconcile_violations(workflow)
    jobs = _jobs(workflow)
    preview, applying = jobs.get(PREVIEW) or {}, jobs.get(APPLYING) or {}
    if not preview or not applying:
        return [f"{name}: {PREVIEW} or {APPLYING} job missing"]
    steps, shown, out = _steps(applying), _steps(preview), []

    def check(label: str, ok: bool) -> None:
        if not ok:
            out.append(f"{name}: {label}")

    check("(i) the applying job runs whenever the page was shown", applying.get("needs") == [PREVIEW])
    check("(i) the applying job's if is the accepted text", str(applying.get("if", "")) == APPLY_IF)
    check("(ii) the applying job declares environment: tf-gated-apply plainly", applying.get("environment") == _ENVIRONMENT)
    others = {jid: job for jid, job in jobs.items() if jid != APPLYING and isinstance(job, dict)}
    named = {jid for jid, job in others.items() if "environment" in job}
    check("(ii) the preview job is the only other job that names an Environment", named == {PREVIEW})
    check("(ii) the preview job names the plan Environment", preview.get("environment") == _PREVIEW_ENVIRONMENT)
    check("(ii) no other job signs in with the apply role", not any(_signs_in(job, _APPLY_ROLE) for job in others.values()))
    check("(ii) the applying job signs in with the apply role", _signs_in(applying, _APPLY_ROLE))
    check("(iii) the preview job's if is the accepted text", str(preview.get("if", "")) == PREVIEW_IF)
    check("(iii) the preview job's steps come in order", _in_order(shown, _PREVIEW_ORDER))
    check("(iii) the preview job needs no other job", "needs" not in preview)
    page = _only(shown, "page")
    check("(iv) the page step runs approval_page.py show", "scripts/ci/approval_page.py show" in str(page.get("run", "")))
    check("(iv) the preview job runs the order check before it signs in", _refuses_first(shown))
    check("(iv) the applying job runs the order check before it signs in", _refuses_first(steps))
    check(
        "(iv) the plan is stored under a key of the run attempt",
        (_only(shown, "persist").get("env") or {}).get("KEY") == _PLAN_KEY,
    )
    check("(iv) the preview job's outputs come from its steps", preview.get("outputs") == PREVIEW_OUTPUTS)
    applies = [step for step in steps if _RUNS_APPLY.search(str(step.get("run", "")))]
    apply_step = _only(steps, "apply")
    check("(v) exactly one step runs terraform apply", len(applies) == 1 and applies[0] is apply_step)
    check("(v) the apply step's if is success()", apply_step.get("if") == "success()")
    check("(v) the apply step applies plan.bin", str(apply_step.get("run", "")).rstrip().endswith("plan.bin"))
    everything = [step for job in jobs.values() if isinstance(job, dict) for step in _steps(job)]
    plans = [step for step in everything if _RUNS_PLAN.search(str(step.get("run", "")))]
    plan_step = _only(shown, "plan")
    check("(vi) exactly one step runs terraform plan", len(plans) == 1 and plans[0] is plan_step)
    check("(vi) the plan takes no state lock", "-lock=false" in str(plan_step.get("run", "")))
    check("(vii) fetch, comparisons, guard and apply come in order", _in_order(steps, _ORDER))
    check("(vii) no step stands between fetch, comparisons, guard and apply", _adjacent(steps, _ORDER))
    chain = [_only(steps, s) for s in _ORDER] + shown + [preview, applying]
    check("(vii) nothing of the chain continues on error", not any("continue-on-error" in part for part in chain))
    check("(vii) each of them runs on success()", all(_only(steps, s).get("if") == "success()" for s in _ORDER[:-1]))
    need = f"needs.{PREVIEW}.outputs."
    check("(vii) fetch_plan reads the stored plan's key", f"{need}plan_key" in _text(_only(steps, "fetch_plan")))
    check("(vii) same_plan reads the shown plan's hash", f"{need}plan_sha256" in _text(_only(steps, "same_plan")))
    compare = str(_only(steps, "same_plan").get("run", ""))
    check("(vii) same_plan compares the fetched plan's sha256", compare == _SAME_PLAN_RUN)
    same_page = _only(steps, "same_page")
    check("(vii) same_page reads the shown page's hash", f"{need}page_sha256" in _text(same_page))
    check("(vii) same_page builds the page again", str(same_page.get("run", "")) == _SAME_PAGE_RUN)
    check("(vii) same_page states the guard's verdict", "steps.guard.outputs.routed" in _text(same_page))
    check(
        "(viii) no step uses the plan review or the persona dispatch gate",
        not any(word in str(step.get("uses", "")) for step in everything for word in _FORBIDDEN_USES)
        and not any(word in str(step.get("run", "")) for step in everything for word in _FORBIDDEN_RUN),
    )
    wanted_block = {"group": _GROUP, "cancel-in-progress": False, "queue": "max"}
    check("(ix) the concurrency block keeps every waiting run", workflow.get("concurrency") == wanted_block)
    check("(ix) no apply job has a group of its own", "concurrency" not in preview and "concurrency" not in applying)
    record = (_only(steps, "record_write").get("with") or {}).get("pre-apply-failure", "")
    listed = {part.split(".")[0] for part in str(record).split("steps.")[1:]}
    check("(x) pre-apply-failure names only the closed allow-list", bool(listed) and listed <= _ALLOW_LIST | {"apply"})
    return out


@registry.register("validate_dispatch_gated_apply_topology", owner="platform")
def validate_dispatch_gated_apply_topology(failed: list[str]) -> None:
    """Assert the one-approval shape of both apply workflows. See module docstring for the invariants."""
    print("\n=== one-approval apply topology guard ===")
    for name in (APPLY_WORKFLOW, RECONCILE_WORKFLOW):
        try:
            workflow = _load(str(_common.ROOT / ".github/workflows" / name))
        except Exception as exc:
            print(f"  FAIL: could not load {name}: {exc}")
            failed.append(f"{_PREFIX}: {name} does not load")
            continue
        found = violations(name, workflow)
        for label in found:
            print(f"  FAIL: {label}")
            failed.append(f"{_PREFIX}: {label}")
        if not found:
            print(f"  PASS: {name}")
    registry.examined(11, unit="topology_invariants")
