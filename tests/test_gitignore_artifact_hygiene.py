"""Regression guard for the coverage-sidefile .gitignore fix (PLAN-coverage-sidefile-gitignore).

Confirms via ".gitignore" and 'git check-ignore' that coverage.py's parallel-mode side-files, the
coverage JSON report and the plain .coverage data file are git-ignored, while '.coveragerc' --
which shares the '.coverage' prefix -- stays trackable. The negative control is load-bearing: it
is what discriminates the correct '.coverage.*' pattern from the over-broad '.coverage*'
shorthand, which would wrongly swallow .coveragerc. It also confirms that a .venv is ignored at any
depth, whether it is a link, a folder or a file, and that .venvrc is not.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _check_ignore(relative_path: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", "-q", relative_path],
        cwd=_REPO_ROOT,
        encoding="utf-8",
        errors="replace",
        text=True,
    )
    assert result.returncode in (0, 1), f"git check-ignore fatal error for {relative_path!r} (returncode={result.returncode})"
    return result.returncode == 0


def test_coverage_artifacts_are_ignored() -> None:
    assert _check_ignore(".coverage"), ".coverage (plain coverage.py data file) should be git-ignored"
    assert _check_ignore(".coverage.json"), ".coverage.json (coverage_baseline.py's JSON report) should be git-ignored"
    assert _check_ignore(".coverage.host1.12345.ab12cd34"), (
        ".coverage.host1.12345.ab12cd34 (coverage.py parallel-mode side-file shape) should be git-ignored"
    )
    assert not _check_ignore(".coveragerc"), (
        ".coveragerc should stay trackable -- if this fails, the ignore pattern is the over-broad "
        "'.coverage*' shorthand instead of the narrow '.coverage.*'"
    )


@pytest.mark.parametrize("linked", [True, False], ids=["link", "folder"])
def test_venv_link_and_folder_are_ignored(tmp_path: Path, linked: bool) -> None:
    repo = tmp_path / "repo"
    target = tmp_path / "target"
    repo.mkdir()
    target.mkdir()
    (target / "pyvenv.cfg").write_text("", encoding="utf-8")

    def git(*args: str) -> str:
        argv = ["git", "-c", "core.excludesFile=/dev/null", *args]
        return subprocess.run(argv, cwd=repo, encoding="utf-8", errors="replace", check=True, stdout=subprocess.PIPE).stdout

    git("init", "-q", "--template=")
    (repo / ".gitignore").write_bytes((_REPO_ROOT / ".gitignore").read_bytes())
    (repo / ".venvrc").write_text("", encoding="utf-8")
    if linked:
        (repo / ".venv").symlink_to(target, target_is_directory=True)
        (repo / "nested").mkdir()
        (repo / "nested" / ".venv").symlink_to(target, target_is_directory=True)
        (repo / "file").mkdir()
        (repo / "file" / ".venv").write_text("", encoding="utf-8")
    else:
        target.rename(repo / ".venv")
    assert git("ls-files", "--others", "--exclude-standard").split() == [".gitignore", ".venvrc"]
