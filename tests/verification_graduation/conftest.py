"""Package conftest for tests/verification_graduation/ (Decision 176 concern-split
decomposition of the former tests/test_verification_graduation.py monolith, SLOC decompose-by-
default -- see AGENTS.md SLOC governance).

Hoists the shared git/seed fixture helpers used across the differential test classes AND the new
loader test classes -- without this conftest the loader classes would need to duplicate ~60 SLOC
or import across test_* modules, which validate_no_cross_test_imports fails in both tiers
(Decision 131 clause 2).
"""

from __future__ import annotations

import subprocess
from pathlib import Path


def _git(repo: Path, args: list[str]) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, f"git {args} failed: {result.stderr}"
    return result


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True)
    _git(repo, ["init", "-q"])
    _git(repo, ["config", "user.email", "test@example.com"])
    _git(repo, ["config", "user.name", "Test"])


def _commit_all(repo: Path, message: str) -> str:
    _git(repo, ["add", "-A"])
    _git(repo, ["commit", "-q", "-m", message])
    return _git(repo, ["rev-parse", "HEAD"]).stdout.strip()
