"""Resolve the pull request a verdict run judges, from GitHub-set workflow_run fields only (T4.2 c9 identity and allowlist).

Never reads workflow_run.pull_requests[] or any trigger-run artifact. Also holds the one stdlib GitHub client the other
verbs call through this module, so tests patch a single seam. Stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

API = "https://api.github.com"
ALLOWED_ROLES = frozenset({"admin", "maintain"})
AGENT_ROLES = frozenset({"write", "maintain", "admin"})
OVERRIDE_WORKFLOW = ".github/workflows/persona-verdict-override.yml"
RESOLUTION = Path("prepared") / "resolution.json"
BODY_CAP = 64 * 1024
READ_TRIES = 3
RETRY_WITHIN = 30.0
FAILED_READS: list[str] = []


def request(
    method: str, url: str, token: str | None, body: Any = None, accept: str = "application/vnd.github+json"
) -> tuple[int, bytes]:
    """GitHub's answer; a read that ends in neither 200 nor 404 is also kept in FAILED_READS, for a caller that needs all."""
    status = 0
    try:
        status, raw = _answer(method, url, token, body, accept)
        return status, raw
    finally:
        if method == "GET" and status not in (200, 404):
            FAILED_READS.append(url)


def _answer(method: str, url: str, token: str | None, body: Any, accept: str) -> tuple[int, bytes]:
    """A read is tried again only while it fails fast, so a caller's own retry loop still ends within its job."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "persona-verdict"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url if url.startswith("https://") else API + url, data=data, headers=headers, method=method)
    tries, started = READ_TRIES if method == "GET" else 1, time.monotonic()
    for left in range(tries - 1, -1, -1):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed https host
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or not left or time.monotonic() - started > RETRY_WITHIN:
                return exc.code, exc.read()
        except OSError:
            if not left or time.monotonic() - started > RETRY_WITHIN:
                raise
        time.sleep(tries - left)
    raise AssertionError("unreachable")


def get_json(path: str, token: str | None) -> Any:
    status, raw = request("GET", path, token)
    if status != 200:
        raise RuntimeError(f"GET {path} returned {status}")
    return json.loads(raw)


def _unresolved(head_sha: str, reason: str) -> dict[str, Any]:
    return {
        "resolved": False,
        "change_id": "",
        "number": 0,
        "head_sha": head_sha,
        "base_sha": "",
        "base_ref": "",
        "draft": False,
        "author_login": "",
        "author_id": 0,
        "allowlisted": False,
        "reason": reason,
    }


def agent_user_id(root: Path | None = None) -> int | None:
    """The agent account's id from the row under root (default: the checked-out main, never the cwd or the PR head)."""
    from scripts.paths import contract_rel  # noqa: PLC0415 - keeps the module's import surface stdlib
    from scripts.session import merge_checks  # noqa: PLC0415

    try:
        if root is None:
            workspace = os.environ.get("GITHUB_WORKSPACE")
            if workspace:
                root = Path(workspace) / "main"
            else:
                from scripts.paths import current  # noqa: PLC0415

                root = current().project_root
        text = (root / contract_rel("project-configuration.yaml")).read_text(encoding="utf-8")
        value = merge_checks.positive_int_row(text, merge_checks.AGENT_USER_ROW)
    except Exception:  # noqa: BLE001 - any error is fail closed
        return None
    return value if isinstance(value, int) else None


def is_recorded_author(
    repo: str, login: str, token: str | None, author_id: int | None = 0, *, root: Path | None = None
) -> bool:
    """Admin or maintainer, or the configured agent account; author_id None takes the id from the permission response.

    An account GitHub does not know (404) is a no. An answer that cannot be read raises, so a caller can tell the two apart.
    """
    # safe="[]" leaves every real login as it is and keeps any other text inside its own path segment.
    segment = urllib.parse.quote(login, safe="[]")
    status, raw = request("GET", f"/repos/{repo}/collaborators/{segment}/permission", token)
    if status == 404:
        return False
    if status != 200:
        raise RuntimeError(f"the author role read returned {status}")
    body = json.loads(raw)
    role = body.get("role_name")
    if not isinstance(role, str) or not role:
        raise RuntimeError("the author role read named no role")
    if role in ALLOWED_ROLES:
        return True
    if role not in AGENT_ROLES:
        return False
    if author_id is None:
        author_id = (body.get("user") or {}).get("id")
    if not isinstance(author_id, int) or isinstance(author_id, bool) or author_id <= 0:
        return False
    agent_id = agent_user_id() if root is None else agent_user_id(root)
    if agent_id is None:
        raise RuntimeError("the configured agent account is unreadable")
    return author_id == agent_id


def is_allowlisted(repo: str, login: str, token: str | None, author_id: int | None = 0, *, root: Path | None = None) -> bool:
    """is_recorded_author with every error read as no."""
    try:
        return is_recorded_author(repo, login, token, author_id, root=root)
    except Exception:  # noqa: BLE001 - any error is fail closed
        return False


def resolve_override(run: dict[str, Any], repo: str, token: str | None, closed: bool = False) -> dict[str, Any]:
    """An approved override run resolves to its PR (open unless closed is set, head unmoved, same repo) with no routes."""
    from scripts.personas import override  # noqa: PLC0415 - override imports this module

    head_sha = str(run.get("head_sha") or "")
    try:
        run_id = int(str(run.get("id")))
        proven = override.approval(repo, token, run_id)
    except (TypeError, ValueError, override.Refused):
        return _unresolved(head_sha, "the override run is not proven")
    if proven is None:
        return _unresolved(head_sha, "the override run holds no proven approval")
    try:
        row = get_json(f"/repos/{repo}/pulls/{proven['pr']}", token)
    except Exception:  # noqa: BLE001 - fail closed
        return _unresolved(head_sha, "the override pull request is unreadable")
    head = row.get("head") if isinstance(row, dict) else None
    if not (
        isinstance(head, dict)
        and (closed or row.get("state") == "open")
        and head.get("sha") == proven["head_sha"]
        and (head.get("repo") or {}).get("full_name") == repo
    ):
        return _unresolved(head_sha, "the override is stale or foreign")
    author = row.get("user") or {}
    return {
        "resolved": True,
        "change_id": f"{repo}#{proven['pr']}",
        "number": int(proven["pr"]),
        "head_sha": proven["head_sha"],
        "base_sha": str((row.get("base") or {}).get("sha") or ""),
        "base_ref": str((row.get("base") or {}).get("ref") or ""),
        "draft": bool(row.get("draft")),
        "author_login": str(author.get("login") or ""),
        "author_id": int(author.get("id") or 0),
        "allowlisted": False,
        "reason": "override",
        "override": {
            k: proven[k]
            for k in ("run_id", "pr", "head_sha", "route", "check_run_id", "ids_digest", "approver", "approved_at", "url")
        },
    }


def trusted_plan_reviewer() -> Any:
    """The module main's registry binds its one apply_verdict persona to: it names the run that starts it and routes it."""
    import yaml  # noqa: PLC0415 - keeps the module's import surface stdlib

    from scripts.personas import execute  # noqa: PLC0415

    workspace = os.environ.get("GITHUB_WORKSPACE")
    root = Path(workspace) / "main" if workspace else execute.ROOT
    names = yaml.safe_load((root / execute.INDEX).read_text(encoding="utf-8")).get("apply_verdict_personas") or []
    bound = execute.load_bound(root, str(names[0])) if len(names) == 1 else None
    if bound is None:
        raise RuntimeError("the trusted plan run has no reviewer: the registry binds no module to its persona")
    return bound


def is_trusted_plan(run: dict[str, Any]) -> bool:
    """The one pull_request_target run that may start a verdict: the workflow its reviewer names (Decision 317 cl.2)."""
    return run.get("event") == "pull_request_target" and run.get("path") == trusted_plan_reviewer().UPSTREAM


def resolve(event: dict[str, Any], repo: str, token: str | None, closed: bool = False) -> dict[str, Any]:
    """The one pull request on the run's head: an open one, or when closed is set and none is open, a closed one."""
    run = event.get("workflow_run") if isinstance(event, dict) else None
    run = run if isinstance(run, dict) else {}
    head_sha = str(run.get("head_sha") or "")
    if run.get("event") == "workflow_dispatch" and run.get("path") == OVERRIDE_WORKFLOW:
        return resolve_override(run, repo, token, closed)
    if run.get("event") != "pull_request" and not is_trusted_plan(run):
        return _unresolved(head_sha, "the trigger run was neither a pull_request event nor the trusted Terraform plan")
    head_repo = (run.get("head_repository") or {}).get("full_name")
    branch = run.get("head_branch")
    if not (head_sha and head_repo and branch):
        return _unresolved(head_sha, "the workflow_run lacks head fields")
    owner = str(head_repo).split("/")[0]
    rows = get_json(
        f"/repos/{repo}/pulls?state={'all' if closed else 'open'}&per_page=100"
        f"&head={urllib.parse.quote(f'{owner}:{branch}', safe=':')}",
        token,
    )
    match = [
        r
        for r in rows
        if isinstance(r, dict)
        and (r.get("head") or {}).get("sha") == head_sha
        and ((r.get("head") or {}).get("repo") or {}).get("full_name") == head_repo
    ]
    if closed:
        match = [r for r in match if r.get("state") == "open"] or match
    if len(match) != 1:
        return _unresolved(head_sha, f"{len(match)} pull requests match the head")
    return _resolved_row(match[0], repo, head_sha, token)


def _resolved_row(row: dict[str, Any], repo: str, head_sha: str, token: str | None) -> dict[str, Any]:
    author = row.get("user") or {}
    login = str(author.get("login") or "")
    author_id = int(author.get("id") or 0)
    allowed = bool(login) and is_allowlisted(repo, login, token, author_id)
    number = int(row["number"])
    body = str(row.get("body") or "")
    oversized = len(body.encode("utf-8")) > BODY_CAP
    return {
        "resolved": True,
        "change_id": f"{repo}#{number}",
        "number": number,
        "head_sha": head_sha,
        "base_sha": str((row.get("base") or {}).get("sha") or ""),
        "base_ref": str((row.get("base") or {}).get("ref") or ""),
        "draft": bool(row.get("draft")),
        "author_login": login,
        "author_id": int(author.get("id") or 0),
        "allowlisted": allowed,
        "reason": "allowlisted" if allowed else "author is not an admin, a maintainer or the configured agent account",
        "body": "" if oversized else body,
        "body_oversized": oversized,
    }


def write_output(**values: str) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            for key, value in values.items():
                handle.write(f"{key}={value}\n")


def main(argv: list[str]) -> int:
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        event = json.load(handle)
    resolution = resolve(event, os.environ["GITHUB_REPOSITORY"], os.environ.get("GH_TOKEN"))
    RESOLUTION.parent.mkdir(parents=True, exist_ok=True)
    RESOLUTION.write_text(json.dumps(resolution, sort_keys=True), encoding="utf-8")
    change = resolution["change_id"] or "none"
    allowed = "true" if resolution["allowlisted"] else "false"
    sha = resolution["head_sha"] if re.fullmatch(r"[0-9a-f]{40}", resolution["head_sha"]) else "unknown"
    override_id = (resolution.get("override") or {}).get("run_id") or "none"
    print(f"PERSONA-VERDICT head_sha={sha} change_id={change} allowlisted={allowed} override={override_id}")
    write_output(allowlisted=allowed)
    return 0
