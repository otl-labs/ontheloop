"""The run-fallback pins validate_persona_verdict_chain reaches through _persona_verdict_keyed (rec-5559).

run-fallback is the one extra keyed job: it runs the persona once on the warm_fetched_escape_hatch role when the run
job's proxy saw the primary provider fail, when a fixture-only drill head asks for it, or when the trusted Terraform
plan started the run (its reviewer's first role is this one, and the run job never accepts that event). Its condition,
the run and prepare outputs that feed it, the per-job PERSONA_ROLE literals, its permissions and Environment and its
closed job-level key set are pinned here, as are prepare's outputs and the route step that writes them. KEYED_IF and
KEYPREP_OK arrive as parameters and nothing is imported from _persona_verdict_keyed.py (no circular import).
"""

from __future__ import annotations

from typing import Any

VERDICT = ".github/workflows/persona-verdict.yml"
FALLBACK_JOB = "run-fallback"
ROLES = {"run": "primary", FALLBACK_JOB: "warm_fetched_escape_hatch"}
PR_EVENT = "github.event.workflow_run.event == 'pull_request'"
TARGET_EVENT = "github.event.workflow_run.event == 'pull_request_target'"
OUTAGE_DISJUNCT = (
    f"(needs.run.outputs.primary_outage == 'true' || needs.prepare.outputs.fallback_drill == 'true' || {TARGET_EVENT})"
)
OUTAGE_ENV = "${{ needs.run.outputs.outage_routes }}"
PERMISSIONS = {"contents": "read", "id-token": "write"}
JOB_KEYS = {"needs", "if", "environment", "runs-on", "timeout-minutes", "outputs", "permissions", "steps"}
ATTEMPT = "${{ github.run_attempt }}"
FALLBACK_OUTPUTS = {"results_attempt": ATTEMPT}
PREPARE_OUTPUTS = {
    "allowlisted": "${{ steps.resolve.outputs.allowlisted }}",
    "fixture": "${{ steps.route.outputs.fixture }}",
    "fallback_drill": "${{ steps.route.outputs.fallback_drill }}",
    "keyed": "${{ steps.route.outputs.keyed }}",
    "nothing_to_post": "${{ steps.route.outputs.nothing_to_post }}",
}
ROUTE_STEP = {
    "name": "Route on the diff",
    "id": "route",
    "env": {"GH_TOKEN": "${{ github.token }}", "PERSONA_SNAPSHOT": "${{ runner.temp }}/snapshot"},
    "working-directory": "${{ runner.temp }}/work",
    "run": 'python3 -I "$GITHUB_WORKSPACE/main/scripts/personas/run.py" route',
}


def run_fallback_condition(keyed_if: str, keyprep_ok: str) -> str:
    """run's own condition, plus the trusted Terraform plan's event: its reviewer starts on this role (Decision 317 cl.1)."""
    either = keyed_if.replace(PR_EVENT, f"({PR_EVENT} || {TARGET_EVENT})")
    return f"{either} && {keyprep_ok} && {OUTAGE_DISJUNCT}"


def _map(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _persona_id(job: dict[str, Any]) -> str | None:
    for step in job.get("steps") or []:
        if isinstance(step, dict) and step.get("name") == "Run the fixture persona":
            return str(step.get("id"))
    return None


def fallback_problems(jobs: dict[str, Any]) -> list[str]:
    w = f"{VERDICT}: run-fallback"
    out: list[str] = []
    fallback, run = _map(jobs.get(FALLBACK_JOB)), _map(jobs.get("run"))
    persona = _persona_id(run)
    want_outputs = {
        "primary_outage": f"${{{{ steps.{persona}.outputs.primary_outage }}}}",
        "outage_routes": f"${{{{ steps.{persona}.outputs.outage_routes }}}}",
        "results_attempt": ATTEMPT,
    }
    if run.get("outputs") != want_outputs:
        out.append(f"{w}: the run job's outputs are not exactly {want_outputs}")
    if _map(jobs.get("prepare")).get("outputs") != PREPARE_OUTPUTS:
        out.append(f"{w}: prepare's outputs are not exactly {sorted(PREPARE_OUTPUTS)} with their pinned expressions")
    # only the steps with the id route are pinned: prepare's job-level env and defaults rest on the operator's review
    steps = _map(jobs.get("prepare")).get("steps") or []
    if [s for s in steps if isinstance(s, dict) and s.get("id") == ROUTE_STEP["id"]] != [ROUTE_STEP]:
        out.append(f"{w}: prepare does not hold exactly one step with the id route, equal to the pinned route step")
    for name, job in jobs.items():
        text = repr({k: v for k, v in _map(job).items() if k != "steps"})
        if name not in ("run", FALLBACK_JOB, "prepare") and any(
            word in text for word in ("primary_outage", "fallback_drill", "outage_routes")
        ):
            out.append(f"{w}: job {name} names primary_outage, outage_routes or fallback_drill")
    for name, role in ROLES.items():
        for step in _map(jobs.get(name)).get("steps") or []:
            if isinstance(step, dict) and step.get("name") == "Run the fixture persona":
                if _map(step.get("env")).get("PERSONA_ROLE") != role:
                    out.append(f"{w}: job {name} PERSONA_ROLE is not exactly {role}")
    if fallback.get("permissions") != PERMISSIONS or fallback.get("permissions") != run.get("permissions"):
        out.append(f"{w}: permissions are not exactly {PERMISSIONS}, run's")
    if fallback.get("environment") != "persona-verdict" or fallback.get("environment") != run.get("environment"):
        out.append(f"{w}: the Environment is not exactly persona-verdict, run's")
    extra = sorted(set(fallback) - JOB_KEYS)
    if extra:
        out.append(f"{w}: job-level keys {extra} are outside the closed set (no strategy, matrix or env)")
    if fallback.get("outputs") != FALLBACK_OUTPUTS:
        out.append(f"{w}: outputs are not exactly the closed set {FALLBACK_OUTPUTS}")
    return out
