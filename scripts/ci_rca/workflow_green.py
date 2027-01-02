"""Read-only probe: is the newest completed run of a workflow on main green? Exit 0 yes, 1 no, 2 UNMEASURABLE."""

from __future__ import annotations

import argparse
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

from scripts import github_repository
from scripts.convergence_health.approvals import _make_github_caller


def assert_workflow_green(workflow: str, gh_caller: Optional[Callable[[str], Any]] = None) -> int:
    name = Path(workflow).name
    try:
        token = os.environ.get("GH_TOKEN", "") or os.environ.get("GITHUB_TOKEN", "")
        if not token:
            print(f"{name}: UNMEASURABLE (no GitHub token)")
            return 2
        caller = gh_caller or _make_github_caller(token)
        owner, repo = github_repository.resolve(None, None)
        url = (
            f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{urllib.parse.quote(name)}/runs"
            "?branch=main&status=completed&per_page=1"
        )
        runs = (caller(url) or {}).get("workflow_runs") or []
        if not runs:
            print(f"{name}: UNMEASURABLE (no completed run)")
            return 2
        conclusion = runs[0].get("conclusion")
    except Exception as exc:  # noqa: BLE001
        print(f"{name}: UNMEASURABLE ({type(exc).__name__})")
        return 2
    print(f"{name}: {conclusion}")
    return 0 if conclusion == "success" else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only check of the newest completed main run of a workflow.")
    parser.add_argument("--assert-workflow-green", required=True, metavar="WORKFLOW")
    return assert_workflow_green(parser.parse_args(argv).assert_workflow_green)


if __name__ == "__main__":
    sys.exit(main())
