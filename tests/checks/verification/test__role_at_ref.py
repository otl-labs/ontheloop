"""Mirror of scripts/checks/verification/_role_at_ref.py on a tmp git repository."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

from scripts.checks.verification import _role_at_ref
from scripts.checks.verification._role_at_ref import role_rel_at_ref
from scripts.paths import role_rel
from scripts.paths.at_ref import FORMER_TABLE
from scripts.paths.roles import ROLES_REL
from scripts.paths.roots import resolve
from tests.fixtures.project_root import make_fixture_project

_OLD_TABLE = (
    "roots: {project: project_root}\nroles:\n"
    "  verification_registry: {root: project, path: config/agent/verification_registry/, required: true}\n"
)
_FORMER = "config/agent/verification_registry/"


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    return tmp_path


def _commit(root: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "-qm", "c")
    return _git(root, "rev-parse", "HEAD")


def test_ref_table_row_resolves_the_old_folder(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    sha = _commit(root, {ROLES_REL: _OLD_TABLE, _FORMER + "entries/a.yaml": "x\n"})
    assert role_rel_at_ref(root, sha, "verification_registry") == _FORMER


def test_ref_from_before_the_table_moved_reads_its_contract_table(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    rows = _OLD_TABLE.replace(_FORMER, "only/in/this/table/")
    sha = _commit(root, {FORMER_TABLE: rows, "only/in/this/table/a.yaml": "x\n"})
    assert role_rel_at_ref(root, sha, "verification_registry") == "only/in/this/table/"


def test_no_table_and_files_at_head_path_resolves_head(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    head = role_rel("verification_registry")
    sha = _commit(root, {head + "entries/a.yaml": "x\n"})
    assert role_rel_at_ref(root, sha, "verification_registry") == head


def test_no_table_and_old_folder_resolves_the_former_path(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    sha = _commit(root, {_FORMER + "entries/a.yaml": "x\n"})
    assert role_rel_at_ref(root, sha, "verification_registry") == _FORMER


def test_nothing_present_gives_the_first_candidate(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    sha = _commit(root, {"README": "x\n"})
    assert role_rel_at_ref(root, sha, "verification_registry") == _FORMER
    assert role_rel_at_ref(root, sha, "plans") == role_rel("plans")


def test_a_given_project_is_used_and_the_running_one_is_not_looked_up(tmp_path: Path) -> None:
    root = _repo(make_fixture_project(tmp_path))
    sha = _commit(root, {"README": "x\n"})
    with patch.object(_role_at_ref, "current", side_effect=AssertionError("ambient project")):
        assert role_rel_at_ref(root, sha, "plans", resolve(root)) == "docs/plans/"
