"""Role-pattern nodes for scripts/checks/verification/validate_tier_demotion_markers.py (Decision 187).

Concern-split from test_validate_tier_demotion_markers.py (near its SLOC cap); builds its own git-repo fixtures. A manifest's
pre_globs may name a path role; the gate resolves each side through that side's own role tables.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks import _common
from scripts.checks.verification import validate_tier_demotion_markers as gate
from scripts.paths.roles import FORMER_TABLE, ROLES_REL

_MANIFEST = "scripts/checks/fake/_manifest.py"
_DECISIONS = (
    "## Decision 501: Authorizes synthetic_check_a's tier demotion for testing (Decided)\n\n"
    "**Status:** Decided\n**Date:** 2026-01-01\n**Decision:** Authorizes synthetic_check_a's tier demotion.\n\n---\n"
)
_FILES = {"src/a/x.py": "", "src/b/y.py": ""}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _repo(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    for stage, files in (("base", base), ("head", head)):
        for rel, content in {**_FILES, "docs/DECISIONS.md": _DECISIONS, **files}.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", stage)
        if stage == "base":
            _git(repo, "update-ref", "refs/remotes/origin/main", _git(repo, "rev-parse", "HEAD"))
    return repo


def _run(repo: Path) -> list[str]:
    failed: list[str] = []
    with patch.object(_common, "ROOT", repo):
        gate.validate_tier_demotion_markers(failed, root=repo)
    return failed


def _table(*rows: str) -> str:
    return "roots: {project: project_root}\nroles:\n" + "".join(f"  {row}\n" for row in rows)


def _role(name: str, path: str) -> str:
    return f"{name}: {{root: project, path: {path}, required: true}}"


def _gated(globs: str, trailer: str = "") -> str:
    return (
        "from scripts.checks._schema import Entry\n\nENTRIES = (\n    Entry(\n"
        '        name="synthetic_check_a",\n        module="scripts.checks.fake.a",\n        pre=True,\n'
        f"        pre_globs={globs},\n    ),{trailer}\n)\n"
    )


_A = _table(_role("work", "src/a/"))
_NAMED = _gated('("role:work/**",)')


def test_naming_the_role_of_the_same_path_is_free(tmp_path: Path) -> None:
    assert _run(_repo(tmp_path, {ROLES_REL: _A, _MANIFEST: _gated('("src/a/**",)')}, {_MANIFEST: _NAMED})) == []


@pytest.mark.parametrize("globs", ['("role:one",)', '("src/b/**",)'])
def test_a_narrower_pattern_fails(tmp_path: Path, globs: str) -> None:
    rows = _table(_role("work", "src/a/"), _role("one", "src/b/y.py"))
    assert _run(_repo(tmp_path, {ROLES_REL: rows, _MANIFEST: _NAMED}, {_MANIFEST: _gated(globs)}))


def test_a_repointed_role_narrows_an_entry_nobody_edited(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    moved = _table(_role("work", "src/b/"))
    assert _run(_repo(tmp_path, {ROLES_REL: _A, _MANIFEST: _NAMED}, {ROLES_REL: moved}))
    out = capsys.readouterr().out
    assert "synthetic_check_a" in out and "role work: src/a/ at the base, src/b/ now" in out


def test_a_role_that_moves_with_its_files_is_free(tmp_path: Path) -> None:
    base = {ROLES_REL: _table(_role("work", "old/")), _MANIFEST: _NAMED, "old/x.py": ""}
    repo = _repo(tmp_path, base, {ROLES_REL: _A})
    _git(repo, "rm", "-q", "-r", "old")
    assert _run(repo) == []


def test_a_role_that_left_the_table_has_no_marker_escape(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    marked = _gated('("role:work/**",)', trailer="  # tier-demotion-approved: dec-501 reason")
    head = {ROLES_REL: _table(_role("other", "src/a/")), _MANIFEST: marked}
    assert _run(_repo(tmp_path, {ROLES_REL: _A, _MANIFEST: _NAMED}, head))
    out = capsys.readouterr().out
    assert "unknown role 'work'" in out and "no marker escape" in out


def test_the_base_side_reads_the_table_a_tree_held_before_the_split(tmp_path: Path) -> None:
    base = {FORMER_TABLE: _A, _MANIFEST: _NAMED}
    assert _run(_repo(tmp_path, base, {ROLES_REL: _A})) == []
    head = {ROLES_REL: _table(_role("work", "src/b/"))}
    (tmp_path / "second").mkdir()
    assert _run(_repo(tmp_path / "second", base, head))
