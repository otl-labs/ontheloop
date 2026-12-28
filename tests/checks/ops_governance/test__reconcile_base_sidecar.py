"""Mirror test of _reconcile_base_sidecar.py (rec-6215): real tmp git repos with an origin/main ref."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest

from scripts.checks.ops_governance import _reconcile_base_sidecar as mod
from scripts.paths import role_rel as _role_rel
from scripts.paths.at_ref import FORMER_TABLE
from scripts.paths.roles import ROLES_REL

_REAL = (Path(__file__).resolve().parents[3] / ROLES_REL).read_text(encoding="utf-8")
_HEAD = "head/sidecar.yaml"
_BASE = "base/sidecar.yaml"
_CURRENT = _role_rel("field_semantics_static")
_DIRECTORY_ROW = "<directory-row>"


def _repo(tmp_path: Path, roles: str | None, files: dict[str, str] | None = None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    contents = dict(files or {})
    if roles is not None:
        contents[ROLES_REL] = roles
    contents.setdefault("keep.txt", "x")
    for rel, text in contents.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo, check=True, capture_output=True)
    return repo


@pytest.fixture(autouse=True)
def _head_role():
    with mock.patch.object(mod, "role_rel", return_value=_HEAD):
        yield


def test_base_sidecar_rel_reads_base_row(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _REAL.replace(_CURRENT, _BASE))
    assert mod.base_sidecar_rel(repo) == _BASE


def test_base_from_before_the_table_moved_reads_its_own_row(tmp_path: Path) -> None:
    repo = _repo(tmp_path, None, {FORMER_TABLE: _REAL.replace(_CURRENT, _BASE)})
    assert mod.base_sidecar_rel(repo) == _BASE


@pytest.mark.parametrize(
    "roles",
    [
        None,
        "not: [valid",
        _REAL.replace("  field_semantics_static:", "  renamed_static:"),
        _REAL.replace("field_semantics_static: {root: project,", "field_semantics_static: {root: instance,"),
        _DIRECTORY_ROW,
    ],
    ids=["no-table", "unparseable", "row-missing", "other-root", "directory-row"],
)
def test_base_sidecar_rel_fallbacks(tmp_path: Path, roles: str | None) -> None:
    if roles == _DIRECTORY_ROW:
        roles = _REAL.replace(_CURRENT, "base/dir/")
    assert mod.base_sidecar_rel(_repo(tmp_path, roles)) == _HEAD


def test_base_sidecar_reads_mapping(tmp_path: Path) -> None:
    repo = _repo(tmp_path, None, {_HEAD: "a: 1\n"})
    assert mod.base_sidecar(repo) == {"a": 1}


@pytest.mark.parametrize("content", [None, "a: [unclosed", "- a\n- b\n"], ids=["missing", "unparseable", "non-mapping"])
def test_base_sidecar_absent_cases(tmp_path: Path, content: str | None) -> None:
    repo = _repo(tmp_path, None, {} if content is None else {_HEAD: content})
    assert mod.base_sidecar(repo) is None
