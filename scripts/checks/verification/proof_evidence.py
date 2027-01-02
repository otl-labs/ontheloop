"""Evidence read-back for post-merge proof PASS rows (rec-6413, rec-5857; docs/contracts/post-merge-proof.yaml).

A PASS row is believed only when GitHub confirms its evidence link: a run, job or check run completed with success on
exactly the row's sha, or a pull-request comment on the linked PR written by a recorded author (resolve_pr.is_recorded_author)
after the implementation merge that names the row's sha. The rules take plain values (Decision 234 cl.4); the reader maps the
GitHub REST bodies onto them. Every read is a repository-pinned path, so an object of another repository reads 404.

CLI: --slug S reads every PASS row of docs/plans/proof/S.yaml on disk and exits 1 on any refusal, whatever the mode.
"""

from __future__ import annotations

import argparse
import http.client
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from scripts import github_repository
from scripts.checks.verification import post_merge_proof as pmp
from scripts.checks.verification import proof_file
from scripts.paths import contract_rel, current
from scripts.personas import resolve_pr
from scripts.roadmap import approved_text_github as gh
from scripts.roadmap import approved_text_provenance as prov

TOKEN_ENV = "PROOF_EVIDENCE_GH_TOKEN"
DEADLINE_SECONDS = 20
REQUEST_TIMEOUT = 10
SHA_PREFIX = 7

KIND_BY_SHAPE = {"actions_run_or_job": "run", "check_run": "check_run", "pr_comment": "comment"}
_RUN_RE = re.compile(r"/actions/runs/([0-9]+)(?:/job/([0-9]+))?$")
_CHECK_RE = re.compile(r"/runs/([0-9]+)$")
_COMMENT_RE = re.compile(r"/pull/([0-9]+)#issuecomment-([0-9]+)$")

Shapes = list[tuple[str, re.Pattern[str]]]
Getter = Callable[[str], Any]
Recorded = Callable[[str, int], bool]


class Link:
    """One evidence URL mapped to a reader kind and its ids; kind None when the shape name is not read back."""

    def __init__(self, name: str, kind: str | None, ids: tuple[int, ...]) -> None:
        self.name, self.kind, self.ids = name, kind, ids


def token() -> str | None:
    return os.environ.get(TOKEN_ENV) or None


def auth_label() -> str:
    return "token" if token() else "anonymous"


def named_shapes(root: Path) -> Shapes:
    """The contract's evidence_url_shapes as (name, compiled pattern) pairs. Raises ValueError when unreadable."""
    try:
        data = yaml.safe_load((root / pmp.contract_path()).read_text(encoding="utf-8"))
        pairs = [(str(row["name"]), re.compile(str(row["pattern"]))) for row in data["evidence_url_shapes"]]
    except (OSError, yaml.YAMLError, KeyError, TypeError, re.error) as exc:
        raise ValueError(f"{pmp.contract_path()}: evidence_url_shapes unreadable: {type(exc).__name__}: {exc}") from exc
    if not pairs:
        raise ValueError(f"{pmp.contract_path()}: evidence_url_shapes is empty")
    return pairs


def kind_of(url: str, shapes: Shapes) -> Link | None:
    """None when no contract shape matches the URL; else the matched shape's reader kind and ids."""
    for name, pattern in shapes:
        if not pattern.fullmatch(url):
            continue
        kind = KIND_BY_SHAPE.get(name)
        regex = {"run": _RUN_RE, "check_run": _CHECK_RE, "comment": _COMMENT_RE}.get(kind or "")
        found = regex.search(url) if regex else None
        ids = tuple(int(g) for g in found.groups() if g) if found else ()
        return Link(name, kind, ids)
    return None


def success_refusal(status: Any, conclusion: Any, head_sha: Any, row_sha: str) -> str | None:
    """A run, job or check run counts only when completed with success on exactly the row's sha."""
    if status != "completed":
        return f"status is {status!r}, not completed"
    if conclusion != "success":
        return f"conclusion is {conclusion!r}, not success"
    if str(head_sha or "").lower() != row_sha.lower():
        return f"head sha {str(head_sha)[:12]} differs from the row sha {row_sha[:12]}"
    return None


def comment_refusal(
    url_pr: int,
    issue_number: int | None,
    recorded: bool,
    login: str | None,
    created_at: datetime | None,
    merge_time: datetime,
    body: Any,
    row_sha: str,
) -> str | None:
    if issue_number != url_pr:
        return f"comment is on issue {issue_number}, not the linked PR {url_pr}"
    if not recorded:
        return f"comment author {login!r} is not a recorded author" if login else "comment has no author login"
    if created_at is None or created_at < merge_time:
        return "comment was created before the implementation merge"
    if row_sha[:SHA_PREFIX].lower() not in str(body or "").lower():
        return f"comment does not name the row sha {row_sha[:SHA_PREFIX]}"
    return None


def parse_time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def default_get(deadline: prov.Deadline) -> Getter:
    """The GitHub reader: one shared deadline, the dedicated token (anonymous when unset), fail closed on any error."""

    def get(path: str) -> Any:
        if deadline.expired():
            raise gh.GitHubError("deadline exceeded")
        timeout = min(float(REQUEST_TIMEOUT), max(deadline.remaining(), 0.1))
        return gh.http_get(f"{gh.API}/{path}", token(), timeout)

    return get


def _repo() -> str:
    return github_repository.full_name()


def default_recorded(root: Path) -> Recorded:
    """The recorded-author question, with the agent account's row read from origin/main, never the tree under validation."""

    def recorded(login: str, user_id: int) -> bool:
        rel = contract_rel("project-configuration.yaml")
        with tempfile.TemporaryDirectory() as tmp:
            shown = subprocess.run(["git", "show", f"origin/main:{rel}"], cwd=root, capture_output=True)
            # An unreadable copy is left absent: the author rule then raises for any role that needs the agent row.
            if shown.returncode == 0:
                copy = Path(tmp) / rel
                copy.parent.mkdir(parents=True)
                copy.write_bytes(shown.stdout)
            return resolve_pr.is_recorded_author(_repo(), login, token(), user_id, root=Path(tmp))

    return recorded


def _comment_author(comment: dict[str, Any], recorded: Recorded) -> tuple[str | None, bool]:
    """The comment's author login and whether it is recorded; raises TypeError on a body of the wrong shape."""
    user = comment.get("user")
    if user is None:
        return None, False
    if not isinstance(user, dict):
        raise TypeError("comment user is not a mapping")
    login = user.get("login")
    if login is None or login == "":
        return None, False
    if not isinstance(login, str):
        raise TypeError("comment user login is not a string")
    user_id = user.get("id")
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        return login, False
    return login, recorded(login, user_id)


def _read(link: Link, row_sha: str, merge_time: datetime, get: Getter, recorded: Recorded) -> str | None:
    repo = _repo()
    if link.kind == "run" and link.ids:
        run_id = link.ids[0]
        run = get(f"repos/{repo}/actions/runs/{run_id}")
        if str((run.get("repository") or {}).get("full_name", "")).lower() != repo.lower():
            return f"run {run_id} belongs to another repository"
        reason = success_refusal(run.get("status"), run.get("conclusion"), run.get("head_sha"), row_sha)
        if reason or len(link.ids) < 2:
            return reason and f"run {run_id}: {reason}"
        job = get(f"repos/{repo}/actions/jobs/{link.ids[1]}")
        if job.get("run_id") != run_id:
            return f"job {link.ids[1]} belongs to run {job.get('run_id')}, not {run_id}"
        reason = success_refusal(job.get("status"), job.get("conclusion"), job.get("head_sha"), row_sha)
        return reason and f"job {link.ids[1]}: {reason}"
    if link.kind == "check_run" and link.ids:
        check = get(f"repos/{repo}/check-runs/{link.ids[0]}")
        reason = success_refusal(check.get("status"), check.get("conclusion"), check.get("head_sha"), row_sha)
        return reason and f"check run {link.ids[0]}: {reason}"
    if link.kind == "comment" and len(link.ids) == 2:
        comment = get(f"repos/{repo}/issues/comments/{link.ids[1]}")
        issue = str(comment.get("issue_url") or "").rstrip("/").rsplit("/", 1)[-1]
        number = int(issue) if issue.isdigit() else None
        login, author_recorded = _comment_author(comment, recorded)
        return comment_refusal(
            link.ids[0],
            number,
            author_recorded,
            login,
            parse_time(comment.get("created_at")),
            merge_time,
            comment.get("body"),
            row_sha,
        )
    if link.kind is None:
        return f"evidence kind {link.name} is not read back"
    return f"evidence kind {link.name} has no parseable ids"


def refusals(
    row: dict[str, Any],
    merge_time: datetime,
    get: Getter,
    shapes: Shapes,
    *,
    slug: str = "",
    mode: str = prov.ENFORCE,
    recorded: Recorded | None = None,
) -> list[str]:
    """Printable refusal lines for one PASS row; prints the row's one status line. A URL matching no shape is not read."""
    url, sha = row.get("evidence_url"), row.get("sha")
    link = kind_of(url, shapes) if isinstance(url, str) else None
    if link is None or not isinstance(sha, str):
        return []
    try:
        reason = _read(link, sha, merge_time, get, recorded or default_recorded(current().project_root))
    except (gh.GitHubError, http.client.HTTPException, AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
        reason = f"unreadable: {exc}"
    step = row.get("step")
    outcome = "accepted" if reason is None else f"refused: {reason}"
    print(f"proof evidence: {mode} {slug} step {step} {outcome} auth={auth_label()}")
    return [] if reason is None else [f"step {step}: evidence refused: {reason}"]


def merge_committed_at(root: Path, sha: str) -> datetime | None:
    shown = subprocess.run(
        ["git", "show", "-s", "--format=%cI", sha],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return parse_time(shown.stdout.strip()) if shown.returncode == 0 else None


def _probe(slug: str, root: Path) -> int:
    proof, error = proof_file.parse((root / proof_file.proof_rel(slug)).read_text(encoding="utf-8"))
    if proof is None:
        print(f"{proof_file.proof_rel(slug)}: {error}")
        return 1
    merge_time = merge_committed_at(root, str(proof.get("implementation_merge")))
    if merge_time is None:
        print(f"implementation_merge {proof.get('implementation_merge')!r} does not resolve in this clone")
        return 1
    shapes = named_shapes(root)
    get = default_get(prov.Deadline(DEADLINE_SECONDS))
    lines: list[str] = []
    for row in proof.get("rows") or []:
        if isinstance(row, dict) and row.get("result") == "PASS":
            lines += refusals(row, merge_time, get, shapes, slug=slug, mode="probe")
    for line in lines:
        print(line)
    return 1 if lines else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read back the evidence links of a proof file's PASS rows")
    parser.add_argument("--slug", required=True)
    args = parser.parse_args(argv)
    root = current().project_root
    return _probe(args.slug, root)


if __name__ == "__main__":
    sys.exit(main())
