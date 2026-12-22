"""List the workflow runs on a PR head that ended startup_failure, with run URLs (rec-6048).

CLI: `bin/venv-python -m scripts.ci.startup_failure_reason (--pr N | --sha SHA) [--workflow FILE]`. Read-only,
unauthenticated public REST (the read surface .claude/hooks/merge_gate.py uses, Decision 264 cl.3). Exit 0 none found,
1 found, 2 unknown (a failed or incomplete read is never clean).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from scripts import repo_identity

API = "https://api.github.com"
PAGE = 100
MAX_PAGES = 20
TIMEOUT = 20

Get = Callable[[str], Any]

HINTS = {
    "pull_request_target": (
        "GitHub's default Actions event policy blocks pull_request_target on public repositories (rec-6037); "
        "an Actions policy must allow the workflow file"
    ),
}


class ReadError(Exception):
    """A GitHub read failed or came back incomplete."""


def http_get(path: str) -> Any:
    req = urllib.request.Request(
        f"{API}{path}", headers={"Accept": "application/vnd.github+json", "User-Agent": "startup-failure-reason"}
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 - fixed https host
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise ReadError(f"{path} answered {exc.code}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ReadError(f"{path} read failed: {exc}") from exc


def _paged(get: Get, path: str, key: str) -> list[dict[str, Any]]:
    sep = "&" if "?" in path else "?"
    items: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        body = get(f"{path}{sep}per_page={PAGE}&page={page}")
        total = body.get("total_count") if isinstance(body, dict) else None
        batch = body.get(key) if isinstance(body, dict) else None
        if not isinstance(total, int) or not isinstance(batch, list):
            raise ReadError(f"{path} returned an unexpected shape")
        items.extend(batch)
        if len(items) >= total:
            return items
        if not batch:
            break
    raise ReadError(f"{path} is short of its total_count")


def head_sha_of_pr(get: Get, repo: str, number: int) -> str:
    sha = (get(f"/repos/{repo}/pulls/{number}").get("head") or {}).get("sha")
    if not isinstance(sha, str) or not sha:
        raise ReadError(f"pull request {number} has no head sha")
    return sha


def find_startup_failures(get: Get, repo: str, sha: str) -> list[dict[str, Any]]:
    suites = _paged(get, f"/repos/{repo}/commits/{sha}/check-suites", "check_suites")
    failed = [
        s for s in suites if (s.get("app") or {}).get("slug") == "github-actions" and s.get("conclusion") == "startup_failure"
    ]
    if not failed:
        return []
    runs = {r.get("check_suite_id"): r for r in _paged(get, f"/repos/{repo}/actions/runs?head_sha={sha}", "workflow_runs")}
    return [{"suite_id": s.get("id"), "run": runs.get(s.get("id"))} for s in failed]


def render(found: list[dict[str, Any]], repo: str) -> list[str]:
    lines: list[str] = []
    for item in found:
        run = item["run"]
        if run is None:
            lines.append(f"STARTUP_FAILURE run unlisted check_suite={item['suite_id']}")
            lines.append("note: the run index can lag; re-run this command in 10 minutes to get the run URL")
            lines.append("hint: none")
            continue
        url = run.get("html_url") or f"https://github.com/{repo}/actions/runs/{run.get('id')}"
        event = run.get("event")
        lines.append(f"STARTUP_FAILURE run={run.get('id')} workflow={run.get('path')} event={event} url={url}")
        hint = HINTS.get(str(event))
        lines.append(f"hint (inferred, not the reason): {hint}" if hint else "hint: none")
        lines.append(
            f"read the reason: WebFetch {url}, ask for the annotation text exactly, and cite that quote as the reason "
            "(a paraphrase is not evidence)"
        )
    lines.append(f"startup_failure runs: {len(found)}")
    return lines


def only_workflow(found: list[dict[str, Any]], workflow: str) -> list[dict[str, Any]]:
    return [item for item in found if item["run"] and str(item["run"].get("path")).endswith(f"/{workflow}")]


def run(argv: list[str], get: Get | None = None) -> int:
    get = get or http_get
    parser = argparse.ArgumentParser(prog="startup_failure_reason")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pr", type=int)
    group.add_argument("--sha")
    parser.add_argument("--repo", default=None)
    parser.add_argument("--workflow", default=None, help="list only this workflow file")
    args = parser.parse_args(argv)
    repo = args.repo or repo_identity.full_name()
    try:
        sha = args.sha or head_sha_of_pr(get, repo, args.pr)
        found = find_startup_failures(get, repo, sha)
    except ReadError as exc:
        print(f"startup_failure_reason: UNKNOWN, read failed: {exc}", file=sys.stderr)
        return 2
    if args.workflow:
        found = only_workflow(found, args.workflow)
    print("\n".join(render(found, repo)))
    return 1 if found else 0


def main() -> int:
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
