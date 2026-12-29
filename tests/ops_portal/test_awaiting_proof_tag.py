"""rec-6732: the one writer of the awaiting-proof tag (scripts.ops_portal.awaiting_proof_tag) over real git repos."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts.ops_portal import awaiting_proof_tag as tag
from tests.fixtures import merge_step_repos as fx
from tests.fixtures import proof_repos as pr
from tests.fixtures.recs_by_tag_page import recs_by_tag_page

_TAG = "awaiting-proof"


class Store:
    """A fake reader and update_rec over one dict of rec rows."""

    def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
        self.rows = rows
        self.writes: list[tuple[str, dict[str, Any]]] = []
        self.fail: set[str] = set()
        self.total_extra = 0
        self.tag_reads: list[dict[str, Any]] = []
        self.read_error: Exception | None = None

    def named(self, verb: str, **kw: Any) -> list[dict[str, Any]]:
        if self.read_error:
            raise self.read_error
        if verb == "recs_by_ids":
            return [dict(self.rows[i]) for i in kw["ids"].split(",") if i in self.rows]
        self.tag_reads.append(kw)
        return [{**r, "total": r["total"] + self.total_extra} for r in recs_by_tag_page(self.rows.values(), kw)]

    def update_rec(self, rec_id: str, updates: dict[str, Any], **_: Any) -> bool:
        if rec_id in self.fail:
            raise RuntimeError("writer down")
        self.writes.append((rec_id, updates))
        self.rows[rec_id].update(updates)
        return True


def _rec(rec_id: str, status: str = "open", tags: list[str] | None = None) -> tuple[str, dict[str, Any]]:
    return rec_id, {"id": rec_id, "status": status, "tags": tags, "last_updated_timestamp": "2026-12-20T10:00:00+00:00"}


def _store(monkeypatch: pytest.MonkeyPatch, *rows: tuple[str, dict[str, Any]]) -> Store:
    store = Store(dict(rows))
    monkeypatch.setattr(tag, "make_reader", lambda: store)
    return store


def _head(repo: Path) -> str:
    return fx.git(repo, "rev-parse", "HEAD")


def _second_plan(repo: Path, slug: str, bundled: list[str], **extra: Any) -> None:
    mapping = pr.plan_mapping(declared=True, bundled=bundled, **extra)
    mapping["slug"] = slug
    fx.write(repo, fx.plan_rel(slug), pr.yaml.safe_dump(mapping, sort_keys=False))
    pr.commit(repo, slug)
    fx.push_main(repo)


def test_awaiting_recs_follow_plan_and_proof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    assert tag.awaiting_recs(repo, build) == {"rec-1": [("demo", [1])]}
    _second_plan(repo, "other", ["rec-1", "rec-2"])
    assert tag.awaiting_recs(repo, _head(repo)) == {"rec-1": [("demo", [1]), ("other", [1])], "rec-2": [("other", [1])]}
    pr.write_proof(repo, build, [pr.row(result="FAIL", sha=build)])
    failed = pr.commit(repo, "proof fails")
    assert tag.awaiting_recs(repo, failed)["rec-1"][0] == ("demo", [1])
    pr.write_proof(repo, build, [pr.row(sha=build)])
    passed = pr.commit(repo, "proof passes")
    assert tag.awaiting_recs(repo, passed) == {"rec-1": [("other", [1])], "rec-2": [("other", [1])]}
    fx.write(repo, pr.PROOF, ": : not yaml [\n")
    broken = pr.commit(repo, "proof unreadable")
    assert tag.awaiting_recs(repo, broken)["rec-1"][0] == ("demo", [1])


def test_awaiting_recs_skip_undeclared_and_ungated_plans(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, build = pr.make_built_repo(tmp_path, monkeypatch, gated=False)
    assert tag.awaiting_recs(repo, build) == {}
    pr.write_plan(repo, declared=False)
    assert tag.awaiting_recs(repo, pr.commit(repo, "undeclared")) == {}
    with pytest.raises(RuntimeError, match="git grep"):
        tag.awaiting_recs(repo, "f" * 40)


def test_reconcile_reads_main_not_the_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    fx.branch(repo)
    pr.write_plan(repo, declared=False)
    pr.commit(repo, "local only")
    store = _store(monkeypatch, _rec("rec-1"))
    assert tag.reconcile(repo, store.update_rec) == 0
    assert store.writes == [("rec-1", {"tags": [_TAG]})]


def test_reconcile_writes_only_the_differences(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    _second_plan(repo, "other", ["rec-3"])
    store = _store(
        monkeypatch, _rec("rec-1", tags=["keep"]), _rec("rec-2", "failed", [_TAG, "keep"]), _rec("rec-3", tags=[_TAG])
    )
    assert tag.reconcile(repo, store.update_rec) == 0
    assert store.writes == [("rec-1", {"tags": ["keep", _TAG]}), ("rec-2", {"tags": ["keep"]})]
    assert store.tag_reads[0]["status"] == "open,failed"
    out = capsys.readouterr().out
    assert "awaiting=2 stamped=1 cleared=1 unchanged=1 failed=0" in out
    store.writes.clear()
    assert tag.reconcile(repo, store.update_rec) == 0 and store.writes == []


def test_reconcile_pages_past_one_hundred_holders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    holders = [f"rec-{n}" for n in range(1, 251)]
    store = _store(monkeypatch, *(_rec(rec_id, tags=["keep", _TAG]) for rec_id in holders))
    assert tag.reconcile(repo, store.update_rec) == 0
    assert sorted(store.writes) == sorted((rec_id, {"tags": ["keep"]}) for rec_id in holders if rec_id != "rec-1")
    assert "awaiting=1 stamped=0 cleared=249 unchanged=1 failed=0" in capsys.readouterr().out
    assert len(store.tag_reads) == 3


def test_one_hundred_holders_make_one_tag_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    for count in (1, 100):
        store = _store(monkeypatch, *(_rec(f"rec-{n}", tags=[_TAG]) for n in range(1, count + 1)))
        assert tag.reconcile(repo, store.update_rec) == 0
        assert len(store.tag_reads) == 1 and len(store.writes) == count - 1


def test_reconcile_never_writes_a_closed_rec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    for status in ("closed", "declined", "superseded"):
        store = _store(monkeypatch, _rec("rec-1", status))
        assert tag.reconcile(repo, store.update_rec) == 0
        assert store.writes == []


def test_unreadable_input_writes_nothing_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    store = _store(monkeypatch, _rec("rec-1"))
    store.read_error = RuntimeError("reader down")
    assert tag.reconcile(repo, store.update_rec) == 1
    store.read_error, store.total_extra = None, 1
    store.rows["rec-1"]["tags"] = [_TAG]
    assert tag.reconcile(repo, store.update_rec) == 1
    store.total_extra = 0
    store.rows["rec-1"]["tags"] = None
    fx.write(repo, fx.plan_rel("bad"), "after_merge_due_days: [\nimplementation_declared: true\n")
    pr.commit(repo, "bad plan")
    fx.push_main(repo)
    assert tag.reconcile(repo, store.update_rec) == 1
    fx.write(repo, fx.plan_rel("bad"), "- after_merge_due_days\n- 'implementation_declared: true'\n")
    pr.commit(repo, "list plan")
    fx.push_main(repo)
    assert tag.reconcile(repo, store.update_rec) == 1
    fx.git(repo, "remote", "set-url", "origin", str(tmp_path / "gone"))
    assert tag.reconcile(repo, store.update_rec) == 1
    assert store.writes == []
    assert capsys.readouterr().err.count("FAIL awaiting-proof: nothing written") == 5


def test_one_failed_write_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    _second_plan(repo, "other", ["rec-2", "rec-9"])
    store = _store(monkeypatch, _rec("rec-1"), _rec("rec-2"))
    store.fail = {"rec-1"}
    assert tag.reconcile(repo, store.update_rec) == 1
    assert store.writes == [("rec-2", {"tags": [_TAG]})]
    captured = capsys.readouterr()
    assert "rec-1: RuntimeError: writer down" in captured.err and "rec-9: a plan bundles it" in captured.err
    assert "stamped=1 cleared=0 unchanged=0 failed=2" in captured.out


def test_a_row_is_read_again_before_its_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    _second_plan(repo, "other", ["rec-2"])
    store = _store(monkeypatch, _rec("rec-1"), _rec("rec-2"))
    real = store.named
    calls: list[str] = []

    def named(verb: str, **kw: Any) -> list[dict[str, Any]]:
        if verb == "recs_by_ids" and "," not in kw["ids"]:
            calls.append(kw["ids"])
            if kw["ids"] == "rec-1":
                store.rows["rec-1"]["status"] = "closed"
            else:
                return []
        return real(verb, **kw)

    store.named = named  # type: ignore[method-assign]
    assert tag.reconcile(repo, store.update_rec) == 1
    assert store.writes == [] and calls == ["rec-1", "rec-2"]
    assert "rec-2: RuntimeError: the reader returns no row" in capsys.readouterr().err


def test_check_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    repo, build = pr.make_built_repo(tmp_path, monkeypatch)
    store = _store(monkeypatch, _rec("rec-1"), _rec("rec-2", tags=[_TAG]))
    assert tag.check(repo) == 1
    out = capsys.readouterr().out
    assert "would stamp rec-1" in out and "would clear rec-2" in out and store.writes == []
    store.rows["rec-1"]["tags"], store.rows["rec-2"]["tags"] = [_TAG], None
    assert tag.check(repo) == 0
    del store.rows["rec-1"]
    assert tag.check(repo) == 1
    store.read_error = RuntimeError("down")
    assert tag.check(repo) == 1
    assert store.writes == []


def test_list_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    repo, _build = pr.make_built_repo(tmp_path, monkeypatch)
    _store(monkeypatch)
    monkeypatch.setattr(tag.paths, "current", lambda: type("C", (), {"project_root": repo})())
    monkeypatch.setattr(tag.paths, "role_rel", lambda role: "docs/plans/")
    assert tag.main(["list"]) == 0
    assert "rec-1: demo steps 1" in capsys.readouterr().out
    fx.git(repo, "remote", "set-url", "origin", str(tmp_path / "gone"))
    assert tag.main(["list"]) == 1
    assert "git fetch origin main failed" in capsys.readouterr().err
