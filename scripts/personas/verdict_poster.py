"""The posting job's last step: post the check bodies that the step before it worked out, with one verdict App token.

It reads to-post.json, checks it against the run's own event, then mints, posts and revokes. This step loads only the
repository files that posting_files.yaml lists for it (tests/personas/test_verdict_poster.py compares the two).
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.personas import app_token, github_client

TO_POST = Path("to-post.json")
KEYS = {"name", "head_sha", "conclusion", "title", "summary", "text"}
NAME = re.compile(r"persona-verdict(-gate|/[a-z][a-z0-9_.]{0,99})")
SHA = re.compile(r"[0-9a-f]{40}")
OVERRIDE_TITLE = re.compile(r"persona-verdict-override \S+ (\S+) \S+ \S+ \S+")
MAX_CHECKS = 40
TEXT_LIMIT = 60000
RETRIES = 3


def head_of(event: Any) -> str:
    """The commit this run judges, from GitHub's event: an override names it in its title, any other run is its head_sha."""
    run = event.get("workflow_run") if isinstance(event, dict) else None
    run = run if isinstance(run, dict) else {}
    if run.get("path") == github_client.OVERRIDE_WORKFLOW:
        match = OVERRIDE_TITLE.fullmatch(str(run.get("display_title") or ""))
        return match.group(1) if match else ""
    return str(run.get("head_sha") or "")


def checked(doc: Any, head: str) -> tuple[int, list[dict[str, Any]]]:
    """(App id, bodies) of a well-formed to-post.json whose every body is a verdict check on head; anything else raises."""
    app = doc.get("app_id") if isinstance(doc, dict) else None
    bodies = doc.get("bodies") if isinstance(doc, dict) else None
    if not isinstance(bodies, list) or len(bodies) > MAX_CHECKS:
        raise ValueError("to-post.json holds no list of checks, or too many")
    if bodies and (type(app) is not int or not SHA.fullmatch(head)):
        raise ValueError("no App id, or the event names no commit")
    for body in bodies:
        if not isinstance(body, dict) or set(body) != KEYS:
            raise ValueError("a check body has other fields")
        if not all(isinstance(body[k], str) for k in KEYS - {"text"}) or not isinstance(body["text"], str | None):
            raise ValueError("a check body field has another type")
        if not NAME.fullmatch(body["name"]) or body["conclusion"] not in ("success", "failure") or body["head_sha"] != head:
            raise ValueError("a check body has another name, conclusion or commit")
    if len({body["name"] for body in bodies}) != len(bodies):
        raise ValueError("two check bodies share a name")
    return app or 0, bodies


def post_check(
    repo: str, token: str | None, body: dict[str, Any], sleep: Callable[[float], None] = time.sleep
) -> dict[str, Any]:
    output = {"title": body["title"][:200], "summary": body["summary"][:TEXT_LIMIT]}
    if body["text"] is not None:
        output["text"] = body["text"][:TEXT_LIMIT]
    sent = {k: body[k] for k in ("name", "head_sha", "conclusion")} | {"status": "completed", "output": output}
    status = 0
    for attempt in range(RETRIES):
        status, raw = github_client.request("POST", f"/repos/{repo}/check-runs", token, sent)
        if status == 201:
            try:
                created = json.loads(raw)
            except (TypeError, ValueError):
                created = None
            return created if isinstance(created, dict) else {}
        if attempt < RETRIES - 1:
            sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"check-run POST for {body['name']} failed with {status}")


def post(repo: str, app: int, bodies: list[dict[str, Any]], sleep: Callable[[float], None] = time.sleep) -> list[str]:
    if not bodies:
        return []
    posted: list[str] = []
    with app_token.session(repo, app) as token:
        for body in bodies:
            created = post_check(repo, token, body, sleep)
            if (created.get("app") or {}).get("id") != app:
                raise RuntimeError("the created check run is not from the verdict App")
            posted.append(body["name"])
    return posted


def main(argv: list[str]) -> int:
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        app, bodies = checked(json.loads(TO_POST.read_text(encoding="utf-8")), head_of(event))
        posted = post(os.environ["GITHUB_REPOSITORY"], app, bodies)
    except app_token.AppTokenError:
        return 1
    except Exception as exc:  # noqa: BLE001 - reported by class only
        print(f"PERSONA-VERDICT FAIL {type(exc).__name__}", flush=True)
        return 1
    print(f"PERSONA-VERDICT posted={len(posted)}")
    return 0
