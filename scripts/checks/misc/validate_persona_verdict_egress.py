"""Static check for the verdict shell's egress filter (PLAN-persona-verdict-shell-deny; T4.32 c7 shell leg).

A job in .github/workflows/persona-verdict*.yml is covered when it holds id-token: write, references a secret other than
its GITHUB_TOKEN, inherits the caller's secrets, or has a row in config/persona_verdict_egress.yaml. Every covered job
starts with the SHA-pinned block-mode filter whose list equals its row, then a behavioural self-check before any step that
can reach a credential. Reads YAML and text only; imports nothing from scripts/personas/. Two derived forms are admitted
(PLAN-persona-verdict-first-key-read): a row entry holding {aws_region}, matched by the workflow's one
${{ needs.<job>.outputs.aws_region }} expression, and provider hosts derived from the committed tier models. A third,
a leading {data_lake_bucket} label (run and run-fallback rows only) resolved from the account-names registry, is
PLAN-persona-run-staging-egress's. The module is
imported by ci_guards/_persona_verdict_keyed.py (misc is upstream of ci_guards; validate_project_region imports only
_common and registry, so there is no cycle).
Allowed-endpoints parsing assumes the pinned harden-runner agent (v0.18.2, SA-16): after the action's trim the
value is split on single spaces (empty tokens skipped) and each token is host:port with the port read by strconv.Atoi, so
a newline, tab or CR between entries makes the agent read the whole value as one malformed entry; the check refuses it.
"""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.checks.ci_guards.validate_project_region import job_outputs_aws_region_via_action
from scripts.checks.misc._persona_verdict_bucket import bucket_value, filter_bucket_label, token_placement_problems
from scripts.checks.misc._persona_verdict_container import (
    BUCKET_TOKEN,
    LAUNCHER,
    RUN_ROLES,
    class_problems,
    is_container_job,
    role_hosts,
    sequence_problems,
)
from scripts.checks.misc._persona_verdict_floor import PROBE_PREFIX, floor_problems, is_floor_line
from scripts.ci.install_python import hashed
from scripts.paths import role_rel


def list_rel() -> str:
    return role_rel("persona_verdict_egress")


WORKFLOW_GLOB = ".github/workflows/persona-verdict*.yml"
PROBE = ".github/workflows/persona-verdict-egress-probe.yml"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ENDPOINT = re.compile(r"^[A-Za-z0-9*.-]+:\d+$")
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.S)
REGION_TOKEN = "{aws_region}"
REGION_EXPR = re.compile(r"\s*needs\.([\w-]+)\.outputs\.aws_region\s*")
REGION_LABEL = re.compile(r"(?:^|\.)[a-z]{2}(?:-[a-z]+)+-[0-9]+(?:\.|:|$)")
WHOLE_LABEL = re.compile(r"(?:^|\.)\{aws_region\}(?:\.|:|$)")
AGENT_TRIM = " \t\n\r\v\f"
AGENT_PORT = re.compile(r"[0-9]{1,5}")
DOCKER_TOKEN = re.compile(r"""(^|[\s;&|(`"'/\\])(sudo\s+)?docker([\s"']|$)""")
INFERENCE_SMOKE_RUN = re.compile(r"\binference-smoke\b")
GLOBAL_STS = "sts.amazonaws.com:443"
INFERENCE_PROVIDER = "docs/contracts/inference-provider.yaml"
SECRET_REF = re.compile(r"(?<![\w.])secrets\b(?!\.GITHUB_TOKEN\b)", re.I)
CHECKOUT = re.compile(r"^actions/checkout@[0-9a-f]{40}$")
MKDIR = 'mkdir -p "$RUNNER_TEMP/work"'
RUN_PREFIX = 'python3 -I "$GITHUB_WORKSPACE/main/scripts/personas/run.py" '
FILTER_WITH = {"egress-policy", "allowed-endpoints", "disable-telemetry", "disable-sudo-and-containers"}
SELF = PROBE_PREFIX + "egress-self-check"


def probe_trigger() -> dict[str, Any]:
    return {
        "pull_request": {
            "paths": [
                "tests/fixtures/persona_verdict/fixture_pr/**",
                role_rel("persona_verdict_egress"),
                role_rel("persona_image"),
                "scripts/personas/egress_*.py",
                "scripts/personas/run.py",
                ".github/workflows/persona-verdict-egress-probe.yml",
            ]
        }
    }


def _drill(verb: str) -> list[tuple[str, str]]:
    return [
        ("drill-floor", "sudo " + PROBE_PREFIX + verb),
        ("drill-self-check", SELF),
        ("drill-fail-closed", PROBE_PREFIX + "egress-fail-closed"),
        ("drill-final-check", SELF),
    ]


LIGHT_INSTALL = "python3 -I scripts/ci/install_python.py light"
PROBE_STEPS = {
    "egress-probe": [
        ("probe-floor", "sudo " + PROBE_PREFIX + "egress-floor"),
        ("probe-egress", PROBE_PREFIX + "egress-probe"),
        ("probe-final-check", SELF),
    ],
    "egress-control": [
        ("control-install", LIGHT_INSTALL),
        ("control-egress", PROBE_PREFIX + "egress-control"),
    ],
    "egress-container": [
        ("container-floor", "sudo " + PROBE_PREFIX + "egress-floor-container"),
        ("container-self-check", SELF),
        ("container-probe", PROBE_PREFIX + "egress-container-request | sudo " + LAUNCHER),
        ("container-final-check", SELF),
    ],
    "egress-container-control": [("container-control", PROBE_PREFIX + "egress-container-control")],
    "egress-fail-closed": _drill("egress-revert-drill"),
    "egress-fail-closed-control": _drill("egress-revert-drill-control"),
    "egress-fail-closed-verdict": [("fail-closed-verdict", PROBE_PREFIX + "egress-fail-closed-verdict")],
}
DRILL_JOBS = ("egress-fail-closed", "egress-fail-closed-control")
VERDICT_JOB = "egress-fail-closed-verdict"
TIMEOUTS = {
    "egress-probe": 5,
    "egress-control": 5,
    "egress-container": 15,
    "egress-container-control": 15,
    "egress-fail-closed": 10,
    "egress-fail-closed-control": 10,
    VERDICT_JOB: 30,
}


def _strip_comment(line: str) -> str:
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def _logical_lines(run: str) -> list[str]:
    return [_strip_comment(line) for line in run.replace("\\\n", " ").splitlines()]


def _flag(value: Any, want: str) -> bool:
    return str(value).lower() == want


def _has_secret(node: Any) -> bool:
    text = json.dumps(node, default=str)
    return any(SECRET_REF.search(body) for body in EXPRESSION.findall(text))


def _id_token_write(perms: Any) -> bool:
    if perms == "write-all":
        return True
    return isinstance(perms, dict) and _flag(perms.get("id-token"), "write")


def _covered(workflow: dict[str, Any], job: dict[str, Any], has_row: bool) -> bool:
    perms = job["permissions"] if "permissions" in job else workflow.get("permissions")
    shared = {"env": workflow.get("env"), "defaults": workflow.get("defaults")}
    return has_row or _id_token_write(perms) or str(job.get("secrets")) == "inherit" or _has_secret(job) or _has_secret(shared)


def _load_list(root: Path, out: list[str]) -> dict[str, Any] | None:
    try:
        data = yaml.safe_load((root / list_rel()).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        out.append(f"{list_rel()} does not parse: {type(exc).__name__}")
        return None
    filt = data.get("filter") if isinstance(data, dict) else None
    if not isinstance(filt, dict) or not all(
        isinstance(filt.get(k), str) for k in ("action", "sha", "version", "agent_sha256")
    ):
        out.append(f"{list_rel()}: filter needs action, sha, version and agent_sha256")
        return None
    if not HEX40.match(filt["sha"]):
        out.append(f"{list_rel()}: filter.sha is not a 40-hex commit")
    if not HEX64.match(filt["agent_sha256"]):
        out.append(f"{list_rel()}: filter.agent_sha256 is missing or not a 64-hex digest")
    if not data.get("filter_supplied"):
        out.append(f"{list_rel()}: filter_supplied is empty")
    if not isinstance(data.get("wildcard_residuals"), list):
        out.append(f"{list_rel()}: wildcard_residuals must be a list")
        return None
    if not isinstance(data.get("jobs"), dict):
        out.append(f"{list_rel()}: jobs must be a mapping")
        return None
    hosts = data.get("provider_hosts", {})
    if not isinstance(hosts, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in hosts.items()):
        out.append(f"{list_rel()}: provider_hosts must map a LiteLLM prefix to a host:port")
        return None
    return data


def _endpoint_problems(where: str, hosts: list[Any], residuals: list[Any], uses_artifact: bool) -> list[str]:
    out: list[str] = []
    for endpoint in map(str, hosts):
        if endpoint.count(REGION_TOKEN) > 1:
            out.append(f"{where}: endpoint {endpoint} holds more than one {REGION_TOKEN}")
            continue
        shaped = endpoint.replace(REGION_TOKEN, "regionx")
        if endpoint.startswith(BUCKET_TOKEN + "."):
            shaped = shaped.replace(BUCKET_TOKEN, "bucketx", 1)
        elif BUCKET_TOKEN in endpoint:
            out.append(f"{where}: endpoint {endpoint}: {BUCKET_TOKEN} must be the whole leading label")
            continue
        host = shaped.rsplit(":", 1)[0]
        if not ENDPOINT.match(shaped):
            out.append(f"{where}: endpoint {endpoint} is not host:port with a numeric port")
            continue
        if REGION_TOKEN in endpoint and not WHOLE_LABEL.search(endpoint):
            out.append(f"{where}: endpoint {endpoint}: {REGION_TOKEN} must fill a whole dot-delimited label")
        if REGION_LABEL.search(endpoint):
            out.append(f"{where}: endpoint {endpoint} names a region id")
        try:
            ipaddress.ip_address(host)
            out.append(f"{where}: endpoint {endpoint} is an IP literal")
        except ValueError:
            pass
        if "execute-api" in host or "lambda-url" in host:
            out.append(f"{where}: endpoint {endpoint} is an execute-api or lambda-url host")
        if "*" in host and not (endpoint in residuals and uses_artifact):
            out.append(f"{where}: wildcard endpoint {endpoint} is outside wildcard_residuals or the job moves no artifact")
    return out


def _needs(job: dict[str, Any]) -> list[str]:
    needs = job.get("needs")
    return [needs] if isinstance(needs, str) else [str(n) for n in needs] if isinstance(needs, list) else []


def _tokenised_endpoints(
    where: str, raw: str, workflow: dict[str, Any], job: dict[str, Any], bucket: str | None = None
) -> tuple[set[str], list[str]]:
    """The filter's endpoints with each admitted aws_region expression replaced by the row token; problems for the rest."""
    out: list[str] = []
    jobs = workflow.get("jobs") or {}

    def admit(match: re.Match[str]) -> str:
        found = REGION_EXPR.fullmatch(match.group(1))
        if not found:
            out.append(
                f"{where}: the filter's allowed-endpoints holds an expression other than needs.<job>.outputs.aws_region"
            )
            return match.group(0)
        needed = found.group(1)
        if needed not in _needs(job) or not job_outputs_aws_region_via_action(jobs.get(needed)):
            out.append(f"{where}: needs.{needed}.outputs.aws_region is not an aws-region action output of a needed job")
        return REGION_TOKEN

    if re.search(r"[{}]", EXPRESSION.sub("", raw)):
        out.append(f"{where}: the filter's allowed-endpoints holds a brace outside an admitted expression")
    value = EXPRESSION.sub(admit, raw)
    if not value.isascii():
        out.append(
            f"{where}: the filter's allowed-endpoints holds a non-ASCII character, which the agent's parser reads differently"
        )
        return set(), out
    value = value.strip(AGENT_TRIM)
    if any(c.isspace() and c != " " for c in value):
        out.append(
            f"{where}: the filter's allowed-endpoints holds whitespace other than a plain space between entries; the agent "
            "splits on single spaces only, so write the list as a folded block (allowed-endpoints: >-)"
        )
    tokens = [t for t in value.split(" ") if t]
    for token in tokens:
        host, colon, port = token.partition(":")
        if not (colon and host and ":" not in port and AGENT_PORT.fullmatch(port) and 1 <= int(port) <= 65535):
            out.append(f"{where}: the filter's allowed-endpoints entry {token!r} is not host:port with a port from 1 to 65535")
    return {filter_bucket_label(t, bucket) for t in tokens}, out


def _provider_hosts_expected(root: Path, data: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    """Role -> provider host for each committed tier row."""
    return role_hosts(root, data)


def _row_host_problems(where: str, root: Path, data: dict[str, Any], row: list[Any], steps: list[Any]) -> list[str]:
    allowed = {GLOBAL_STS, f"sts.{REGION_TOKEN}.amazonaws.com:443", f"ssm.{REGION_TOKEN}.amazonaws.com:443"}
    supplied = {str(h) for h in data["filter_supplied"]}
    rest = {str(e) for e in row} - allowed
    rest = {e for e in rest if e.rsplit(":", 1)[0] not in supplied and e not in map(str, data["wildcard_residuals"])}
    smoke = any(isinstance(s, dict) and INFERENCE_SMOKE_RUN.search(str(s.get("run", ""))) for s in steps)
    if not smoke:
        return [f"{where}: host {e} is outside sts and ssm for a job that runs no inference-smoke verb" for e in sorted(rest)]
    hosts, out = _provider_hosts_expected(root, data)
    want = set(hosts.values())
    if rest != want:
        out.append(f"{where}: provider hosts {sorted(rest)} differ from the committed tier models' {sorted(want)}")
    return out


def _uses_comment_ok(text: str, uses: str, version: str) -> bool:
    lines = [ln.strip().removeprefix("- ").strip() for ln in text.splitlines() if f"uses: {uses}" in ln]
    return bool(lines) and all(re.fullmatch(rf"uses: {re.escape(uses)}\s+#\s*{re.escape(version)}", ln) for ln in lines)


def _step0_problems(
    where: str,
    step: dict[str, Any],
    filt: dict[str, Any],
    row: list[Any],
    text: str,
    workflow: dict[str, Any],
    job: dict[str, Any],
    bucket: str | None = None,
) -> list[str]:
    out: list[str] = []
    uses = f"{filt['action']}@{filt['sha']}"
    if step.get("uses") != uses:
        return [f"{where}: step 0 must use exactly {uses}"]
    if not _uses_comment_ok(text, uses, filt["version"]):
        out.append(f"{where}: the filter's uses line must carry the version comment # {filt['version']}")
    if "if" in step or "continue-on-error" in step:
        out.append(f"{where}: the filter step has an if: or continue-on-error")
    with_ = step.get("with") or {}
    if set(with_) != FILTER_WITH:
        out.append(f"{where}: the filter's with: keys must be exactly {sorted(FILTER_WITH)}")
        return out
    if with_["egress-policy"] != "block":
        out.append(f"{where}: egress-policy must be block")
    if not _flag(with_["disable-telemetry"], "true"):
        out.append(f"{where}: disable-telemetry must be true")
    if not _flag(with_["disable-sudo-and-containers"], "false"):
        out.append(f"{where}: disable-sudo-and-containers must be false")
    if any("${{" in str(v) for k, v in with_.items() if k != "allowed-endpoints"):
        out.append(f"{where}: a filter with: value other than allowed-endpoints holds an expression")
    listed, problems = _tokenised_endpoints(where, str(with_["allowed-endpoints"]), workflow, job, bucket)
    out.extend(problems)
    if listed != set(map(str, row)):
        out.append(f"{where}: allowed-endpoints differ from the job's row in {list_rel()}")
    return out


def _checkout_problems(where: str, step: dict[str, Any], probe: bool) -> list[str]:
    with_ = step.get("with") or {}
    keys = set(with_)
    want = {"persist-credentials"} if probe else {"persist-credentials", "path"}
    out: list[str] = []
    if not CHECKOUT.match(str(step.get("uses"))):
        out.append(f"{where}: a checkout before the self-check is not SHA-pinned actions/checkout")
    if not _flag(with_.get("persist-credentials"), "false"):
        out.append(f"{where}: a checkout before the self-check must set persist-credentials false")
    if not probe and with_.get("path") != "main":
        out.append(f"{where}: a checkout before the self-check must use path main")
    extra = keys - want - ({"ref"} if with_.get("ref") == "${{ github.sha }}" else set())
    if extra:
        out.append(f"{where}: a checkout before the self-check has with: inputs {sorted(extra)}")
    return out


def _self_check_ok(step: dict[str, Any], probe: bool, seen_main: bool) -> bool:
    run = str(step.get("run", "")).strip()
    if {"if", "continue-on-error", "shell", "env", "working-directory"} & set(step):
        return False
    if probe:
        return run in (PROBE_PREFIX + "egress-probe", PROBE_PREFIX + "egress-self-check")
    return run == RUN_PREFIX + "egress-self-check" and seen_main


def _order_problems(where: str, steps: list[Any], probe: bool) -> list[str]:
    out: list[str] = []
    seen_main = False
    for step in steps[1:]:
        if not isinstance(step, dict):
            out.append(f"{where}: a step is not a mapping")
            continue
        if _has_secret({"env": step.get("env"), "with": step.get("with")}):
            out.append(f"{where}: a step before the self-check references a secret")
        if str(step.get("uses", "")).startswith("actions/checkout@"):
            out.extend(_checkout_problems(where, step, probe))
            seen_main = seen_main or (step.get("with") or {}).get("path") == "main"
        elif str(step.get("run", "")).strip() != MKDIR and not is_floor_line(str(step.get("run", ""))):
            if not _self_check_ok(step, probe, seen_main):
                out.append(
                    f"{where}: the first step after the filter that is not a checkout or the work-directory mkdir "
                    "must be the self-check"
                )
            return out
    out.append(f"{where}: no self-check step")
    return out


def _job_problems(
    rel: str, name: str, workflow: dict[str, Any], data: dict[str, Any], text: str, root: Path, bucket: str | None = None
) -> list[str]:
    out: list[str] = []
    where, probe, job, row = f"{rel}::{name}", rel == PROBE, workflow["jobs"][name], data["jobs"][rel][name]
    steps = job.get("steps") or []
    if "defaults" in job or "defaults" in workflow:
        out.append(f"{where}: a covered job or its workflow sets defaults:, which can change how the self-check runs")
    if "uses" in job or "container" in job or "services" in job:
        out.append(f"{where}: a covered job has a job-level uses:, container: or services:")
    if job.get("runs-on") != "ubuntu-latest":
        out.append(f"{where}: runs-on must be exactly ubuntu-latest")
    if any(DOCKER_TOKEN.search(line) for s in steps if isinstance(s, dict) for line in _logical_lines(str(s.get("run", "")))):
        out.append(f"{where}: a covered job runs a docker command")
    if _has_secret({"job_env": job.get("env"), "workflow_env": workflow.get("env")}):
        out.append(f"{where}: the job's or the workflow's env: holds a secrets expression")
    if not steps or not isinstance(steps[0], dict):
        return [*out, f"{where}: no steps"]
    out.extend(_step0_problems(where, steps[0], data["filter"], row, text, workflow, job, bucket))
    if is_container_job(job):
        hosts, found = _provider_hosts_expected(root, data)
        out.extend(found)
        out.extend(class_problems(where, rel, workflow, job, row, hosts))
        if where in RUN_ROLES:
            out.extend(sequence_problems(root))
    else:
        out.extend(_row_host_problems(where, root, data, row, steps))
    out.extend(_order_problems(where, steps, probe))
    out.extend(floor_problems(rel, name, job))
    uses_artifact = any(
        isinstance(s, dict) and str(s.get("uses", "")).startswith(("actions/upload-artifact@", "actions/download-artifact@"))
        for s in steps
    )
    out.extend(_endpoint_problems(where, row, data["wildcard_residuals"], uses_artifact))
    return out


def _probe_job_problems(name: str, want: list[tuple[str, str]], job: dict[str, Any]) -> list[str]:
    out: list[str] = []
    keys = {"runs-on", "timeout-minutes", "permissions", "steps"}
    keys |= {"continue-on-error"} if name in DRILL_JOBS else {"needs", "if"} if name == VERDICT_JOB else set()
    if set(job) - keys:
        out.append(f"{PROBE}: job {name} has keys beyond {sorted(keys)}")
    perms = {"actions": "read", "contents": "read"} if name == VERDICT_JOB else {"contents": "read"}
    if job.get("timeout-minutes") != TIMEOUTS[name] or job.get("permissions") != perms:
        out.append(f"{PROBE}: job {name} must have timeout-minutes {TIMEOUTS[name]} and permissions {perms}")
    if (job.get("continue-on-error") is True) != (name in DRILL_JOBS):
        out.append(f"{PROBE}: continue-on-error must be true on the two drill jobs and absent elsewhere")
    if name == VERDICT_JOB and (job.get("needs") != list(DRILL_JOBS) or str(job.get("if")).strip() != "always()"):
        out.append(f"{PROBE}: job {name} must need both drill jobs and run if: always()")
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    if [(s.get("id"), str(s.get("run", "")).strip()) for s in steps if s.get("run")] != want:
        out.append(f"{PROBE}: job {name} run lines drift from the scope row")
    if name in DRILL_JOBS and [s.get("name") for s in steps if str(s.get("id", "")).startswith("drill-")] != [
        i for i, _ in want
    ]:
        out.append(f"{PROBE}: job {name} drill step names must equal their ids")
    if name == VERDICT_JOB and [s.get("env") for s in steps if s.get("run")] != [{"GH_TOKEN": "${{ github.token }}"}]:
        out.append(f"{PROBE}: job {name} env must be exactly GH_TOKEN: github.token")
    if name in ("egress-control", "egress-container-control") and any(
        "harden-runner" in str(s.get("uses", "")) for s in steps
    ):
        out.append(f"{PROBE}: {name} must run without the filter")
    return out


def light_install(root: Path) -> str:
    """The one install line for a job that needs pyyaml: pip's, until the compiled files carry hashes, then the script's."""
    return LIGHT_INSTALL if hashed(root) else "pip install pyyaml -c requirements.txt"


def _probe_problems(workflow: dict[str, Any], install: str) -> list[str]:
    out: list[str] = []
    flags: dict[Any, Any] = workflow
    triggers = flags.get("on", flags.get(True))
    if workflow.get("name") != "persona-verdict-egress-probe":
        out.append(f"{PROBE}: name must be persona-verdict-egress-probe")
    if triggers != probe_trigger():
        out.append(f"{PROBE}: the trigger or its paths drift from the scope row")
    if workflow.get("permissions") != {}:
        out.append(f"{PROBE}: top-level permissions must be {{}}")
    jobs = workflow.get("jobs") or {}
    if set(jobs) != set(PROBE_STEPS):
        out.append(f"{PROBE}: jobs must be exactly {sorted(PROBE_STEPS)}")
    for name, steps in PROBE_STEPS.items():
        want = [(step, install if run == LIGHT_INSTALL else run) for step, run in steps]
        out.extend(_probe_job_problems(name, want, jobs.get(name) or {}))
    return out


def check_tree(root: Path) -> tuple[list[str], int]:
    out: list[str] = []
    files = sorted(root.glob(WORKFLOW_GLOB))
    data = _load_list(root, out)
    if data is None:
        return out, len(files)
    rows: dict[str, dict[str, Any]] = data["jobs"]
    docs: dict[str, tuple[dict[str, Any], str]] = {}
    for path in files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        loaded = yaml.safe_load(text)
        if isinstance(loaded, dict):
            docs[rel] = (loaded, text)
    if PROBE not in docs:
        out.append(f"{PROBE} is missing")
    else:
        out.extend(_probe_problems(docs[PROBE][0], light_install(root)))
    for rel, jobs in rows.items():
        for name in jobs:
            declared = (docs.get(rel, ({}, ""))[0].get("jobs") or {}).get(name)
            if declared is None or not _covered(docs[rel][0], declared, True):
                out.append(f"{list_rel()}: row {rel}::{name} names no existing covered job")
    bucket = None
    if any(BUCKET_TOKEN in str(e) for jobs in rows.values() for row in (jobs or {}).values() for e in row):
        bucket, found = bucket_value(root)
        out.extend(found)
    out.extend(token_placement_problems(data, bucket))
    for rel, (workflow, text) in docs.items():
        for name, job in (workflow.get("jobs") or {}).items():
            has_row = name in (rows.get(rel) or {})
            if not _covered(workflow, job, has_row):
                continue
            if not has_row:
                out.append(f"{rel}::{name}: a covered job has no row in {list_rel()}")
                continue
            out.extend(_job_problems(rel, name, workflow, data, text, root, bucket))
    return out, len(files)


@registry.register("validate_persona_verdict_egress", owner="platform")
def validate_persona_verdict_egress(failed: list[str]) -> None:
    """Refuse a covered verdict job without the pinned egress filter, its row's list and the self-check.

    Declares examined(workflow files read, unit="workflows") (Decision 170).
    """
    print("\n=== persona verdict egress filter (T4.32 c7 shell leg) ===")
    problems, examined = check_tree(_common.ROOT)
    registry.examined(examined, unit="workflows")
    for problem in problems:
        print(f"  FAIL: {problem}")
        failed.append(f"persona verdict egress: {problem}")
    if not problems:
        print(f"  PASS: {examined} workflow(s) satisfy the egress filter rules")
