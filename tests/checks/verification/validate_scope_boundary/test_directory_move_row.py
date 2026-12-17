"""The declared_directory_move sanction kind end to end on a temporary git repo (rec-6324)."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import yaml as _yaml

from scripts.checks.verification.validate_scope_boundary import validate_scope_boundary

from .conftest import (
    _DEFAULT_SANCTION_ROWS,
    _commit_all,
    _git,
    _init_repo,
    _write_capabilities,
    _write_contract,
    _write_plan,
)

_FILES = {"a.txt": "one", "sub/b.txt": "two", "sub/c.txt": "three"}
_MOVE_ROWS = [
    {
        "file": "cfgdir/old/",
        "action": "Delete",
        "purpose": "move",
        "moved_to": "cfgdir/new/",
        "old_path_kept_in": ["app/kept.md"],
    },
    {"file": "cfgdir/new/", "action": "Create", "purpose": "move"},
]


def _run(
    tmp_path: Path,
    mutate: Callable[[Path], None] | None = None,
    scope: list[dict] | None = None,
    base_rows: dict | None = None,
    work_rows: dict | None = None,
) -> list[str]:
    repo = tmp_path / "repo"
    _init_repo(repo)
    _write_contract(repo, base_rows)
    _write_capabilities(repo)
    for rel, text in _FILES.items():
        (repo / "cfgdir" / "old" / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / "cfgdir" / "old" / rel).write_text(text, encoding="utf-8")
    scope = _MOVE_ROWS if scope is None else scope
    _write_plan(repo, "mv", scope, declared=False)
    base = _commit_all(repo, "base")
    _git(repo, ["update-ref", "refs/remotes/origin/main", base])
    shutil.move(str(repo / "cfgdir" / "old"), str(repo / "cfgdir" / "new"))
    if mutate:
        mutate(repo)
    if work_rows is not None:
        _write_contract(repo, work_rows)
    rel = _write_plan(repo, "mv", scope, declared=True)
    _commit_all(repo, "declare")
    changed = _git(repo, ["diff", "--name-only", "--no-renames", base, "HEAD"]).stdout.split()
    failed: list[str] = []
    validate_scope_boundary(failed, plan_paths=[rel], changed_files=changed, root=repo)
    return failed


def _write(rel: str, text: str) -> Callable[[Path], None]:
    def go(repo: Path) -> None:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")

    return go


def test_identical_pair_admitted(tmp_path: Path) -> None:
    assert _run(tmp_path) == []


def test_edited_file_in_move_stops(tmp_path: Path) -> None:
    failed = _run(tmp_path, _write("cfgdir/new/sub/b.txt", "edited"))
    paths = {f.split("'")[1] for f in failed}
    assert paths == {"cfgdir/old/sub/b.txt", "cfgdir/new/sub/b.txt"}


def test_new_file_under_target_stops(tmp_path: Path) -> None:
    failed = _run(tmp_path, _write("cfgdir/new/extra.txt", "new"))
    assert [f.split("'")[1] for f in failed] == ["cfgdir/new/extra.txt"]


def test_undeclared_move_stops(tmp_path: Path) -> None:
    plain = [
        {"file": "cfgdir/old/", "action": "Delete", "purpose": "m"},
        {"file": "cfgdir/new/", "action": "Create", "purpose": "m"},
    ]
    failed = _run(tmp_path, scope=plain)
    assert len(failed) == 6


def test_refused_move_stops_every_file(tmp_path: Path) -> None:
    rows = _yaml.safe_load(_yaml.dump(_DEFAULT_SANCTION_ROWS))
    rows["declared_directory_move"]["trigger"]["refused_roots"] = ["cfgdir/"]
    failed = _run(tmp_path, base_rows=rows, work_rows=rows)
    assert len(failed) == 6


def test_rule_is_read_at_base(tmp_path: Path) -> None:
    without = {k: v for k, v in _DEFAULT_SANCTION_ROWS.items() if k != "declared_directory_move"}
    failed = _run(tmp_path, base_rows=without, work_rows=_DEFAULT_SANCTION_ROWS)
    assert len([f for f in failed if "cfgdir/" in f]) == 6
    wide = _yaml.safe_load(_yaml.dump(_DEFAULT_SANCTION_ROWS))
    wide["declared_directory_move"]["trigger"]["record_roots"].append("app/")
    shutil.rmtree(tmp_path / "repo")
    failed = _run(
        tmp_path,
        _write("app/ref.md", "cfgdir/old"),
        scope=[*_MOVE_ROWS, {"file": "app/ref.md", "action": "Create", "purpose": "r"}],
        work_rows=wide,
    )
    assert any("app/ref.md" in f and "cfgdir/old/" in f for f in failed)


def test_old_path_reference_outside_allow_list_fails(tmp_path: Path) -> None:
    def mutate(repo: Path) -> None:
        _write("app/ref.md", "see cfgdir/old/a.txt")(repo)
        _write("app/kept.md", "cfgdir/old")(repo)

    scope = [
        *_MOVE_ROWS,
        {"file": "app/ref.md", "action": "Create", "purpose": "r"},
        {"file": "app/kept.md", "action": "Create", "purpose": "k"},
    ]
    failed = _run(tmp_path, mutate, scope=scope)
    assert len(failed) == 1 and "app/ref.md" in failed[0] and "cfgdir/old/" in failed[0]
