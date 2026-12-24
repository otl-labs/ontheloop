"""The portal and sync caches live under the runtime root, one path per cache (rec-5956)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.ops_portal import _common, decisions, execution_plans
from scripts.paths import ProjectRootNotFound, current
from scripts.sync import ops as sync_ops
from tests.fixtures.project_root import fixture_project  # noqa: F401

_PULLED = ("ops_decisions", "ops_execution_plans")


def _old_copy(root: Path, table: str) -> Path:
    path = root / "logs" / sync_ops._TABLE_TO_LOCAL[table]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"id": "stale"}\n', encoding="utf-8")
    return path


def test_decisions_cache_resolves_under_runtime_root(
    fixture_project: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    logs = current().runtime_root / "logs"
    assert _common.decisions_jsonl() == logs / ".decisions-index.jsonl" == sync_ops.cache_path("ops_decisions")
    assert execution_plans.execution_plans_jsonl() == logs / ".execution-plans-index.jsonl"
    assert execution_plans.execution_plans_jsonl() == sync_ops.cache_path("ops_execution_plans")
    assert logs == fixture_project / "ontheloop" / ".local" / "logs"


def test_priority_queue_and_retired_recs_keep_the_old_home(fixture_project: Path) -> None:  # noqa: F811
    queue = fixture_project / "logs" / "priority-queue" / ".priority-queue.jsonl"
    assert sync_ops.cache_path("ops_priority_queue") == queue
    stale = fixture_project / "logs" / ".recommendations-log.jsonl"
    stale.parent.mkdir(parents=True)
    stale.write_text("{}\n", encoding="utf-8")
    sync_ops._delete_retired_recs_cache()
    assert not stale.exists()


def test_sync_writes_the_new_home_then_deletes_the_old_copy(fixture_project: Path) -> None:  # noqa: F811
    old = [_old_copy(fixture_project, table) for table in _PULLED]
    queue = _old_copy(fixture_project, "ops_priority_queue")
    with patch("scripts.sync.ops._pull_via_reader", return_value=[]):
        assert sync_ops.sync()["failed"] == []
    for table in _PULLED:
        assert sync_ops.cache_path(table).is_file()
    assert [p.exists() for p in old] == [False, False]
    assert queue.is_file()


def test_a_failed_pull_keeps_the_old_copy(fixture_project: Path) -> None:  # noqa: F811
    old = [_old_copy(fixture_project, table) for table in _PULLED]
    with patch("scripts.sync.ops._pull_via_reader", return_value=None):
        sync_ops.sync()
    assert [p.exists() for p in old] == [True, True]
    assert not sync_ops.cache_path("ops_decisions").exists()


def test_an_undeletable_old_copy_is_logged_not_raised(
    fixture_project: Path,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    old = _old_copy(fixture_project, "ops_decisions")
    with patch("pathlib.Path.unlink", side_effect=OSError("denied")):
        sync_ops._delete_superseded_copy("ops_decisions")
    assert old.exists()
    assert "could not delete the old ops_decisions cache" in caplog.text


@pytest.mark.parametrize(
    ("accessor", "write"),
    [
        (
            "scripts.ops_portal.decisions.decisions_jsonl",
            lambda: decisions.file_decision({"decision_id": 73, "title": "t", "status": "Decided"}, _skip_sync=True),
        ),
        ("scripts.ops_portal.decisions.decisions_jsonl", lambda: decisions.update_decision("dec-001", {"status": "x"})),
        (
            "scripts.ops_portal.execution_plans.execution_plans_jsonl",
            lambda: execution_plans.save_execution_plan({"rec_id": "rec-042"}),
        ),
    ],
    ids=["file_decision", "update_decision", "save_execution_plan"],
)
def test_the_path_resolves_before_the_warehouse_write(accessor: str, write: Callable[[], object]) -> None:
    module = accessor.rsplit(".", 1)[0]
    patches = [patch(accessor, side_effect=ProjectRootNotFound("no project")), patch(f"{module}._ducklake_write")]
    if module.endswith("decisions"):
        patches += [
            patch(f"{module}.gate_write"),
            patch(f"{module}.DecisionRecord.model_validate"),
            patch(f"{module}._fetch_decision_from_reader", return_value={"id": "dec-001", "title": "t"}),
        ]
    mocks = [p.start() for p in patches]
    try:
        with pytest.raises(ProjectRootNotFound):
            write()
        mocks[1].assert_not_called()
    finally:
        patch.stopall()
