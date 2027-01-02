#!/usr/bin/env python3
"""The approval page of an apply run's plan: built by the job that makes the plan, and built again by the job that applies.

  order  both jobs, before any credential: refuse a second attempt of the run, so an approval never reaches another plan,
         and a run that a newer one has overtaken, so an older plan never lands over a newer one. Reads this workflow's
         run listing.
  show   the preview job: build the page with show_plan_names.sh, write it to --out and print page_sha256 as a step
         output line.
  check  the job that applies: build the page again from the plan it fetched and refuse unless its sha256 is PAGE_SHA256.

The page depends on the plan, the root's literals and the guard's verdict alone, so the same plan gives the same page in
both jobs and any other plan stops the apply. Stdlib only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    # Run as a file under python3 -I, from the repository root, which is then not on sys.path.
    sys.path.append(str(Path.cwd()))

from scripts.ci import waiting_apply  # noqa: E402

APPLY_WORKFLOW = "terraform-apply-sandbox.yml"
API = "https://api.github.com"
PAGES = 10

Api = Callable[[str], Any]


class Refused(Exception):
    """No approval is asked for this run."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_page(root: str, plan_json: str, verdict: str) -> bytes:
    script = Path(__file__).with_name("show_plan_names.sh")
    done = subprocess.run(["bash", str(script), root, plan_json, verdict], capture_output=True, check=False)
    if done.returncode != 0 or not done.stdout:
        raise Refused("the page could not be built")
    return done.stdout


def refuse_out_of_order(api: Api, repo: str, run_id: int) -> None:
    """Read the listing, newest first, down to this run; a newer push or dispatch run of main that succeeded refuses."""
    if run_id <= 0:
        raise Refused("this run has no id")
    for page in range(1, PAGES + 1):
        runs = api(f"/repos/{repo}/actions/workflows/{APPLY_WORKFLOW}/runs?per_page=100&page={page}")["workflow_runs"]
        newer = waiting_apply.newer_applied_run_url(runs, run_id)
        if newer:
            raise Refused(f"a newer apply run has already succeeded ({newer}); dispatch the workflow on main instead")
        if not runs or any(int(run["id"]) <= run_id for run in runs):
            return
    raise Refused("this run is not among the newest runs of the workflow, so its place in the order is unknown")


def refuse_second_attempt(attempt: str) -> None:
    """A run is used once: GitHub records an approval for the run, not for its attempt, so it would count for a later plan."""
    if attempt != "1":
        raise Refused("a run plans and applies once; dispatch the workflow on main instead")


def _github(token: str) -> Api:
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "approval-page", "Accept": "application/vnd.github+json"}

    def api(path: str) -> Any:
        with urllib.request.urlopen(urllib.request.Request(API + path, headers=headers), timeout=60) as resp:  # noqa: S310
            return json.loads(resp.read())

    return api


def _order(_args: argparse.Namespace) -> int:
    env = os.environ
    refuse_second_attempt(env.get("GITHUB_RUN_ATTEMPT", ""))
    api = _github(env.get("GH_TOKEN", ""))
    refuse_out_of_order(api, env.get("GITHUB_REPOSITORY", ""), int(env.get("GITHUB_RUN_ID", "0")))
    print("APPLY_ORDER_HELD")
    return 0


def _show(args: argparse.Namespace) -> int:
    page = build_page(args.root, args.plan_json, args.verdict)
    Path(args.out).write_bytes(page)
    print(f"page_sha256={sha256(page)}")
    return 0


def _check(args: argparse.Namespace) -> int:
    want = os.environ.get("PAGE_SHA256", "")
    got = sha256(build_page(args.root, args.plan_json, args.verdict))
    if not want or got != want:
        raise Refused(f"the plan is not the one the approval page showed (page {got}, shown {want})")
    print(f"APPROVAL_PAGE_SAME {got}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="approval_page.py")
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("order")
    for name in ("show", "check"):
        built = sub.add_parser(name)
        built.add_argument("--root", required=True)
        built.add_argument("--plan-json", required=True)
        built.add_argument("--verdict", required=True, choices=("PASS", "BLOCKED"))
    sub.choices["show"].add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        return {"order": _order, "show": _show, "check": _check}[args.mode](args)
    except Refused as exc:
        print(f"::error::APPROVAL_PAGE_REFUSED {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(f"::error::APPROVAL_PAGE_REFUSED unreadable input ({type(exc).__name__})", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
