"""Environment and git concern for session_preflight."""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts import paths


def _print_activate_hint() -> None:
    if sys.platform == "win32":
        print("Run: source .venv/Scripts/activate  # Git Bash on Windows")
    else:
        print("Run: source .venv/bin/activate")


def check_venv() -> bool:
    """Return True if sys.executable is the venv of this project.

    Primary check: resolve sys.executable's parent chain to find a .venv directory and compare it against the project
    root's .venv. Accepts any platform's layout (`bin/python` on Linux and macOS, `Scripts/python.exe` on Windows).

    Fallback: accepts any interpreter when the project root has a venv of its own, whatever the folder is called.
    """
    exe = Path(sys.executable).resolve()
    # Walk parents to find the enclosing .venv directory
    for parent in exe.parents:
        if parent.name == ".venv":
            if parent == (paths.current().project_root / ".venv").resolve():
                return True
            break
    # Never matched against the folder's name: a clone may keep an old name after the repository is renamed.
    return (paths.current().project_root / ".venv" / "pyvenv.cfg").exists()


def is_worktree() -> bool:
    """Return True if the current working directory is a git worktree, not the main repo."""
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=None,  # use actual cwd so the result reflects where we are
    )
    if result.returncode != 0:
        return False
    toplevel = Path(result.stdout.strip()).resolve()
    cwd = Path.cwd().resolve()
    return toplevel != cwd


def get_git_status() -> tuple[str, bool, list[str]]:
    """Return (branch, has_uncommitted_changes, stash_entries)."""
    branch_result = subprocess.run(
        ["git", "branch", "--show-current"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=paths.current().project_root,
    )
    branch = branch_result.stdout.strip() if branch_result.returncode == 0 else "unknown"

    status_result = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=paths.current().project_root,
    )
    uncommitted = bool(status_result.stdout.strip()) if status_result.returncode == 0 else False

    stash_result = subprocess.run(
        ["git", "stash", "list"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=paths.current().project_root,
    )
    stash_lines = [line.strip() for line in stash_result.stdout.splitlines() if line.strip()]

    return branch, uncommitted, stash_lines


def check_main_freshness() -> dict:
    """Fetch origin/main and report divergence vs the current branch HEAD.

    Best-effort: never raises on network/git failure. Returns a dict with:
        status: "ok" | "fetch_failed" | "diff_failed"
        fetched_at: ISO8601 timestamp of the fetch attempt
        commits_behind: int | None  -- commits in origin/main not in HEAD
        commits_ahead: int | None   -- commits in HEAD not in origin/main
        main_files_changed_since_branch: list[str] -- files touched on
            origin/main since the branch's merge-base with main

    Consumers: planning/implement skills read this to detect stale branches
    before launching critique subagents and before code-review diffs.
    """
    fetched_at = datetime.now(timezone.utc).isoformat()
    try:
        fetch_result = subprocess.run(
            ["git", "fetch", "origin", "main", "--quiet"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            cwd=paths.current().project_root,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "fetch_failed",
            "fetched_at": fetched_at,
            "error": str(exc)[:300],
            "commits_behind": None,
            "commits_ahead": None,
            "main_files_changed_since_branch": [],
        }

    if fetch_result.returncode != 0:
        return {
            "status": "fetch_failed",
            "fetched_at": fetched_at,
            "error": fetch_result.stderr.strip()[:300],
            "commits_behind": None,
            "commits_ahead": None,
            "main_files_changed_since_branch": [],
        }

    counts_result = subprocess.run(
        ["git", "rev-list", "--left-right", "--count", "origin/main...HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=paths.current().project_root,
    )
    if counts_result.returncode != 0:
        return {
            "status": "diff_failed",
            "fetched_at": fetched_at,
            "commits_behind": None,
            "commits_ahead": None,
            "main_files_changed_since_branch": [],
        }
    parts = counts_result.stdout.strip().split()
    commits_behind = int(parts[0]) if len(parts) >= 1 and parts[0].isdigit() else 0
    commits_ahead = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0

    files_changed: list[str] = []
    if commits_behind > 0:
        merge_base_result = subprocess.run(
            ["git", "merge-base", "HEAD", "origin/main"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=paths.current().project_root,
        )
        if merge_base_result.returncode == 0:
            merge_base = merge_base_result.stdout.strip()
            diff_result = subprocess.run(
                ["git", "diff", "--name-only", f"{merge_base}..origin/main"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=paths.current().project_root,
            )
            if diff_result.returncode == 0:
                files_changed = [line for line in diff_result.stdout.splitlines() if line.strip()]

    return {
        "status": "ok",
        "fetched_at": fetched_at,
        "commits_behind": commits_behind,
        "commits_ahead": commits_ahead,
        "main_files_changed_since_branch": files_changed,
    }


# How many commits the likely-resolved correlation is given. It must outlive the lag between a fix and its triage, which the
# earlier default of five commits did not.
MAIN_COMMIT_CORRELATION_WINDOW: int = 60


def _get_recent_main_commits(n: int = MAIN_COMMIT_CORRELATION_WINDOW) -> list[dict]:
    """Return the last *n* commits on origin/main as structured dicts.

    Each dict has keys: sha, date (ISO), subject, files (list of changed paths).
    Returns [] on subprocess failure or when origin/main is unreachable.
    Does NOT call git fetch -- relies on origin/main already being fresh from
    check_main_freshness().
    """
    try:
        result = subprocess.run(
            [
                "git",
                "log",
                "origin/main",
                f"-n{n * 3 + 5}",
                "--format=COMMIT:%H|%aI|%s",
                "--name-only",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            cwd=paths.current().project_root,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []

    if result.returncode != 0:
        return []

    commits: list[dict] = []
    current: dict | None = None
    for line in result.stdout.splitlines():
        if line.startswith("COMMIT:"):
            if current is not None and len(commits) < n:
                commits.append(current)
            parts = line[7:].split("|", 2)
            current = {
                "sha": parts[0] if len(parts) > 0 else "",
                "date": parts[1] if len(parts) > 1 else "",
                "subject": parts[2] if len(parts) > 2 else "",
                "files": [],
            }
        elif line.strip() and current is not None:
            current["files"].append(line.strip())
    if current is not None and len(commits) < n:
        commits.append(current)
    return commits


def _print_recent_main_commits(commits: list[dict]) -> None:
    """Print the Recent main commits context block."""
    print("\n--- Recent main commits ---")
    if not commits:
        print("  (none fetched -- offline or origin/main unreachable)")
    else:
        for c in commits:
            sha_short = (c.get("sha") or "")[:8]
            date_part = (c.get("date") or "")[:10]
            subject = c.get("subject") or ""
            print(f"  {date_part} {sha_short} {subject}")
    print()
