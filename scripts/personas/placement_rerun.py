"""Re-run a persona-verdict run's failed jobs when every one stopped at the egress self-check on an AWS runner placement.

GitHub places a share of ubuntu-latest jobs on AWS (NIC enp39s0); the pinned harden-runner agent writes its rules for eth0, so
the self-check fails closed before any credential step and the pull request gets no verdict (rec-5455,
step-security/harden-runner#721). This verb asks GitHub to re-run exactly such failed jobs on a fresh runner, only on the
closed signature below, with the pull request's head unchanged and below attempt 3. It never relaxes a containment check. Every
refusal and error line is a fixed token set; no API text other than matched integers and job names is printed. Remove this
verb and persona-placement-rerun.yml when harden-runner filters the default-route interface (reversal of Decision 267's Update
of 2026-11-30, rec-5812). Verdict-shell code (Decision 205 cl.2): scripts/personas/ is outside the persona image's build.copy.
Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

WORKFLOW_PATH = ".github/workflows/persona-verdict.yml"
ATTEMPT_CAP = 3
SELF_CHECK_STEP = "Check the egress filter"
CREDENTIAL_STEPS = {
    "run": "Run the fixture persona",
    "run-fallback": "Run the fixture persona",
    "post": "Post the check runs",
    "smoke": "Smoke the primary role",
    "refusal": "Show the role refuses a job outside the Environment",
}
AWS_VENDOR = "Amazon EC2"
ALLOWED_FAIL_IDS = frozenset({"default_iface", "raw_ip_443"})
LOG_CAP = 20_000_000
_POSITIVE = re.compile(r"[1-9][0-9]{0,17}")
_TITLE = re.compile(r"persona-verdict pull_request ([0-9a-f]{40})")
_STAMP = re.compile(r"^\d{4}-\d\d-\d\dT[0-9:.]+Z ")
_PLACEMENT = re.compile(r"EGRESS-PLACEMENT vendor=(.+?) iface=(\S*)\s*")
_FAIL = re.compile(r"EGRESS-SELF-CHECK FAIL((?: [a-z0-9_]+)*)\s*")


class Refused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ApiError(Exception):
    def __init__(self, step: str, status: int) -> None:
        super().__init__(step)
        self.step = step
        self.status = status


def _open(req: urllib.request.Request) -> Any:
    return urllib.request.urlopen(req, timeout=30)  # noqa: S310 - GITHUB_API_URL is the runner's own API endpoint


def _call(step: str, method: str, url: str, token: str) -> bytes:
    req = urllib.request.Request(
        url,
        method=method,
        data=b"" if method == "POST" else None,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "persona-placement-rerun",
        },
    )
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with _open(req) as resp:
            return bytes(resp.read(LOG_CAP))
    except urllib.error.HTTPError as exc:
        raise ApiError(step, exc.code) from None
    except (urllib.error.URLError, OSError, ValueError):
        raise ApiError(step, 0) from None


def _json(step: str, url: str, token: str) -> Any:
    try:
        return json.loads(_call(step, "GET", url, token))
    except ValueError:
        raise ApiError(step, 0) from None


def _dig(obj: Any, *keys: str) -> Any:
    for key in keys:
        obj = obj.get(key) if isinstance(obj, dict) else None
    return obj


def _positive(name: str) -> int:
    value = os.environ.get(name, "")
    if not _POSITIVE.fullmatch(value):
        raise Refused("bad_input")
    return int(value)


def _check_run(run: Any, run_id: int, attempt: int, repo: str) -> str:
    if _dig(run, "path") != WORKFLOW_PATH:
        raise Refused("not_persona_verdict")
    if _dig(run, "repository", "full_name") != repo:
        raise Refused("foreign_repository")
    if _dig(run, "head_branch") != "main":
        raise Refused("not_main")
    if _dig(run, "event") != "workflow_run":
        raise Refused("not_workflow_run")
    if _dig(run, "status") != "completed":
        raise Refused("not_completed")
    if _dig(run, "conclusion") != "failure":
        raise Refused("not_failure")
    if _dig(run, "run_attempt") != attempt:
        raise Refused("attempt_mismatch")
    if attempt >= ATTEMPT_CAP:
        raise Refused("attempt_cap")
    title = _TITLE.fullmatch(str(_dig(run, "display_title")))
    if title is None:
        raise Refused("not_pull_request")
    return title.group(1)


def _failed_jobs(jobs: Any) -> list[dict[str, Any]]:
    rows = [j for j in (_dig(jobs, "jobs") or []) if isinstance(j, dict)]
    if any(j.get("conclusion") in ("cancelled", "timed_out") for j in rows):
        raise Refused("job_cancelled")
    failed = [j for j in rows if j.get("conclusion") == "failure"]
    if not failed:
        raise Refused("no_failed_job")
    for job in failed:
        name = job.get("name")
        if name not in CREDENTIAL_STEPS:
            raise Refused("foreign_job")
        steps = sorted((s for s in job.get("steps") or [] if isinstance(s, dict)), key=lambda s: s.get("number", 0))
        first = next((s for s in steps if s.get("conclusion") == "failure"), None)
        if first is None or first.get("name") != SELF_CHECK_STEP:
            raise Refused("first_failed_step")
        credential = [s for s in steps if s.get("name") == CREDENTIAL_STEPS[name]]
        if not credential or any(s.get("conclusion") != "skipped" for s in credential):
            raise Refused("credential_step_ran")
    return failed


def _check_log(text: str) -> None:
    lines = [_STAMP.sub("", line) for line in text.splitlines()]
    placement = next((line for line in lines if line.startswith("EGRESS-PLACEMENT ")), None)
    match = _PLACEMENT.fullmatch(placement) if placement is not None else None
    if match is None or not match.group(2):
        raise Refused("no_placement_line")
    if match.group(1) != AWS_VENDOR:
        raise Refused("not_aws")
    if match.group(2) == "eth0":
        raise Refused("iface_eth0")
    fail = next((line for line in lines if line.startswith("EGRESS-SELF-CHECK FAIL")), None)
    parsed = _FAIL.fullmatch(fail) if fail is not None else None
    if parsed is None:
        raise Refused("no_fail_line")
    ids = set(parsed.group(1).split())
    if "default_iface" not in ids or not ids <= ALLOWED_FAIL_IDS:
        raise Refused("fail_set")


def _check_pulls(pulls: Any, sha: str, repo: str) -> None:
    open_prs = [p for p in pulls if isinstance(p, dict) and p.get("state") == "open"] if isinstance(pulls, list) else []
    if not open_prs:
        raise Refused("no_open_pr")
    same = [p for p in open_prs if _dig(p, "head", "sha") == sha]
    if len(same) > 1:
        raise Refused("several_open_prs")
    if not same:
        raise Refused("head_moved")
    if _dig(same[0], "head", "repo", "full_name") != repo:
        raise Refused("fork_head")


def _decide(api: str, repo: str, run_id: int, attempt: int, token: str) -> list[str]:
    base = f"{api}/repos/{repo}/actions"
    run = _json("run", f"{base}/runs/{run_id}", token)
    sha = _check_run(run, run_id, attempt, repo)
    failed = _failed_jobs(_json("jobs", f"{base}/runs/{run_id}/attempts/{attempt}/jobs?per_page=100", token))
    for job in failed:
        job_id = job.get("id")
        if not isinstance(job_id, int):
            raise ApiError("jobs", 0)
        _check_log(_call("log", "GET", f"{base}/jobs/{job_id}/logs", token).decode("utf-8", errors="replace"))
    _check_pulls(_json("pulls", f"{api}/repos/{repo}/commits/{sha}/pulls?per_page=100", token), sha, repo)
    return sorted(str(j["name"]) for j in failed)


def main(argv: Sequence[str]) -> int:
    try:
        run_id = _positive("PLACEMENT_RUN_ID")
        attempt = _positive("PLACEMENT_RUN_ATTEMPT")
        api = os.environ.get("GITHUB_API_URL", "").rstrip("/")
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        token = os.environ.get("GH_TOKEN", "")
        if not (api and repo and token):
            raise ApiError("run", 0)
        names = _decide(api, repo, run_id, attempt, token)
        _call("rerun", "POST", f"{api}/repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs", token)
    except Refused as refusal:
        print(f"PLACEMENT-RERUN outcome=refused reason={refusal.reason}")
        return 0
    except ApiError as err:
        print(f"PLACEMENT-RERUN outcome=error step={err.step} status={err.status}")
        return 1
    print(f"PLACEMENT-RERUN outcome=requested run={run_id} attempt={attempt} jobs={','.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
