"""The reconcile gate's base-revision sidecar read follows origin/main's own role row (rec-6215).

Split from test_validate_reconcile_pending_gate.py (at its SLOC cap). Real tmp git repos, never the real checkout.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest

from scripts.checks.ops_governance import validate_reconcile_pending_gate as gate
from scripts.paths import ProjectRootNotFound, role_rel
from scripts.paths.roles import ROLES_REL

_REAL_ROLES = (Path(__file__).resolve().parents[3] / ROLES_REL).read_text(encoding="utf-8")
_SIDECAR = "dormant_ops_tables:\n  ops_priority_queue:\n    columns:\n      rec_id: {}\nsmoke_ops_tables: {}\n"
_OLD = "old/place/sidecar.yaml"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _repo(tmp_path: Path, base_roles: str | None, base_sidecar_rel: str, head_sidecar: str = _SIDECAR) -> Path:
    repo = tmp_path / "repo"
    (repo / "docs" / "contracts").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t.com")
    _git(repo, "config", "user.name", "t")
    if base_roles is not None:
        (repo / ROLES_REL).parent.mkdir(parents=True)
        (repo / ROLES_REL).write_text(base_roles, encoding="utf-8")
    (repo / "docs" / "contracts" / "ops_decisions.yaml").write_text("fields:\n  id: {}\n", encoding="utf-8")
    base_file = repo / base_sidecar_rel
    base_file.parent.mkdir(parents=True, exist_ok=True)
    base_file.write_text(_SIDECAR, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    base_file.unlink()
    head = repo / role_rel("field_semantics_static")
    head.parent.mkdir(parents=True, exist_ok=True)
    head.write_text(head_sidecar, encoding="utf-8")
    return repo


def _roles_with_row(path: str) -> str:
    old = f"path: {role_rel('field_semantics_static')}"
    assert old in _REAL_ROLES
    return _REAL_ROLES.replace(old, f"path: {path}")


def test_base_sidecar_read_follows_base_role_row(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _roles_with_row(_OLD), _OLD)
    assert gate._diff_added_columns(repo) == {}


def test_base_without_role_table_reads_head_path(tmp_path: Path) -> None:
    repo = _repo(tmp_path, None, role_rel("field_semantics_static"))
    head = repo / role_rel("field_semantics_static")
    head.write_text(_SIDECAR.replace("rec_id: {}", "rec_id: {}\n      new_col: {}"), encoding="utf-8")
    assert gate._diff_added_columns(repo) == {"ops_priority_queue": {"new_col"}}


def test_telemetry_hold_unresolvable_project(capsys: pytest.CaptureFixture[str]) -> None:
    with mock.patch.object(gate, "role_rel", side_effect=ProjectRootNotFound("none")):
        assert gate._telemetry_hold_cli() == 1
    assert "TELEMETRY_HOLD_ERROR" in capsys.readouterr().err
