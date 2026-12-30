"""The trailer_unclosed alarm (rec-7669): selection, filing, clearing, probe and reconcile; fakes only, no network."""

from __future__ import annotations

import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pytest

from scripts.ci import batch_alarm as ba
from scripts.ci import unclosed_trailer as ut
from scripts.ci.deploy_gate import Git
from src.lambdas.ducklake_writer import closure_record_gate
from src.row_rules.closure_record import AWAITING_PROOF_TAG, control_segments
from tests.fixtures.portal_gate import assert_portal_gate_clean

ROOT = Path(__file__).resolve().parents[2]
URL = "https://github.com/o/r/actions/runs/9"
LATE = ut.OVERDUE_AFTER_S + 600


class Reader:
    def __init__(self, rows: list[dict[str, Any]], alarms: Optional[list[dict[str, Any]]] = None, fail: bool = False) -> None:
        self.rows, self.alarms, self.fail = rows, alarms or [], fail

    def named(self, verb: str, **params: Any) -> list[dict[str, Any]]:
        if self.fail:
            raise RuntimeError("reader down")
        assert verb == "recs_by_ids"
        wanted = params["ids"].split(",")
        return [r for r in self.rows if r["id"] in wanted]

    def current_state(self, table: str, row_filter: str) -> list[dict[str, Any]]:
        if self.fail:
            raise RuntimeError("reader down")
        return list(self.alarms)


class Portal:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, verb: str, payload: dict[str, Any]) -> Any:
        self.calls.append((verb, payload))
        return "rec-9001"


def rec(rec_id: str = "rec-11", status: str = "open", tags: Optional[list[str]] = None) -> dict[str, Any]:
    return {"id": rec_id, "status": status, "file": "scripts/rec_trailer.py", "tags": tags or []}


def census(*ids: str, covers: Optional[bool] = True, route: str = "static") -> dict[str, Any]:
    return {"ids": list(ids), "entries": [{"rec_id": i, "route": route} for i in ids], "covers": covers, "prev": None}


def alarm(rec_id: str = "rec-11") -> dict[str, Any]:
    context = f"class=trailer_unclosed rec={rec_id} merge=m reason=decided_open run={URL}"
    return {"id": "rec-9001", "source": ba.ALARM_SOURCE, "status": "open", "context": context}


def run(
    doc: Optional[dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    alarms: Optional[list[dict[str, Any]]] = None,
    record: Optional[dict[str, Any]] = None,
    git: Any = None,
    now: Optional[float] = None,
) -> Portal:
    portal = Portal()
    ba.act_unclosed(
        doc,
        record if record is not None else {"head": "h", "prev": None},
        "h",
        time.time() if now is None else now,
        URL,
        portal=portal,
        rows=alarms or [],
        reader=Reader(rows),
        git=git,
    )
    return portal


def chain(tmp_path: Path, *messages: str) -> tuple[list[str], Git]:
    """Single-parent commits, oldest first; origin/main points at the tip."""
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

    def git(*args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=tmp_path, capture_output=True, text=True, check=True, env={**env, "PATH": "/usr/bin:/bin"}
        )
        return result.stdout.strip()

    git("init", "-q", "-b", "main")
    shas = []
    for message in messages:
        git("commit", "-q", "--allow-empty", "-m", message)
        shas.append(git("rev-parse", "HEAD"))
    git("update-ref", "refs/remotes/origin/main", shas[-1])
    return shas, Git(str(tmp_path))


def test_refused_rec_files_one_alarm() -> None:
    portal = run(census("rec-11"), [rec()])
    assert [v for v, _ in portal.calls] == ["file"]
    fields = portal.calls[0][1]
    assert fields["source"] == "full_tier_batch_alarm" and fields["priority"] == "High"
    for token in ("class=trailer_unclosed", "rec=rec-11", "merge=h", "reason=decided_open", f"run={URL}"):
        assert token in fields["context"]
    assert fields["acceptance"].endswith("scripts.ci.unclosed_trailer --assert-closed rec-11")
    assert_portal_gate_clean("ops_recommendations", fields, insert=True)


def test_deferred_rec_files_nothing() -> None:
    assert run(census("rec-11", covers=False, route="junit"), [rec()]).calls == []


def test_awaiting_proof_rec_files_nothing() -> None:
    held = rec(tags=[AWAITING_PROOF_TAG])
    assert run(census("rec-11"), [held]).calls == []
    assert run(census("rec-11", covers=None, route="junit"), [held]).calls == []


def test_unreadable_rec_files_one_alarm() -> None:
    portal = run(census("rec-11", covers=None, route="junit"), [rec()])
    assert [v for v, _ in portal.calls] == ["file"] and "rec=rec-11" in portal.calls[0][1]["context"]


def test_rec_the_reader_does_not_return_files_one_alarm_without_tags() -> None:
    portal = run(census("rec-404"), [])
    assert [v for v, _ in portal.calls] == ["file"]
    assert portal.calls[0][1]["tags"] == [] and portal.calls[0][1]["file"] == ba.ALARM_FILE


def test_overdue_open_rec_files_one_alarm(tmp_path: Path) -> None:
    shas, git = chain(tmp_path, "c0", "one\n\nResolves: rec-11", "two\n\nResolves: rec-11, rec-404", "c3")
    portal = run(None, [rec()], record={"head": "h", "prev": shas[-1]}, git=git, now=time.time() + LATE)
    assert [v for v, _ in portal.calls] == ["file"]
    context = portal.calls[0][1]["context"]
    assert "reason=overdue" in context and f"merge={shas[2]}" in context and "rec=rec-11" in context


def test_merge_inside_the_bound_files_nothing(tmp_path: Path) -> None:
    shas, git = chain(tmp_path, "c0", "one\n\nResolves: rec-11")
    record = {"head": "h", "prev": shas[-1]}
    assert run(None, [rec()], record=record, git=git).calls == []
    assert run(None, [rec()], record=record, git=git, now=time.time() - LATE).calls == []


def test_merge_after_prev_files_nothing(tmp_path: Path) -> None:
    shas, git = chain(tmp_path, "c0", "c1", "one\n\nResolves: rec-11")
    record = {"head": "h", "prev": shas[1]}
    assert run(None, [rec()], record=record, git=git, now=time.time() + LATE).calls == []


def test_open_rec_already_alarmed_writes_nothing() -> None:
    assert run(census("rec-11"), [rec()], alarms=[alarm()]).calls == []
    assert run(None, [rec()], alarms=[alarm()]).calls == []


def test_closed_rec_clears_its_alarm() -> None:
    for status in ("closed", "declined", "superseded"):
        portal = run(None, [rec(status=status)], alarms=[alarm()])
        assert [v for v, _ in portal.calls] == ["close"], status
        assert portal.calls[0][1]["id"] == "rec-9001"
        assert portal.calls[0][1]["resolution"] == f"Cleared: rec-11 reads {status} ({URL})"


def test_failed_rec_keeps_its_alarm() -> None:
    assert run(None, [rec(status="failed")], alarms=[alarm()]).calls == []
    assert run(census("rec-11"), [rec(status="failed")], alarms=[alarm()]).calls == []


def test_failed_rec_without_alarm_files_one() -> None:
    assert [v for v, _ in run(census("rec-11"), [rec(status="failed")]).calls] == ["file"]


def test_alarm_carries_the_named_recs_project_tags() -> None:
    portal = run(census("rec-11"), [rec(tags=["ws-ci-reform", "other"])])
    assert portal.calls[0][1]["tags"] == ["ws-ci-reform"]


def test_unclosed_class_runs_when_the_range_record_is_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    shas, git = chain(tmp_path, "c0", "one\n\nResolves: rec-12")
    doc = {**census("rec-11"), "prev": shas[-1]}
    portal = Portal()
    ba.act_unclosed(
        doc, None, "h", time.time() + LATE, URL, portal=portal, rows=[], reader=Reader([rec(), rec("rec-12")]), git=git
    )
    assert sorted(p["context"].split()[1] for _, p in portal.calls) == ["rec=rec-11", "rec=rec-12"]
    skipped = run(census("rec-11"), [rec()])
    assert [v for v, _ in skipped.calls] == ["file"]
    assert "overdue leg skipped" in capsys.readouterr().out


def test_unreadable_census_artifact_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ba.tempfile, "gettempdir", lambda: str(tmp_path))
    assert ba._read_census() is None
    path = tmp_path / "trailer_acceptance" / "trailer_census.json"
    path.parent.mkdir()
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        ba._read_census()
    path.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError):
        ba._read_census()
    path.write_text('{"ids": []}', encoding="utf-8")
    assert ba._read_census() == {"ids": []}


def test_reader_error_raises(tmp_path: Path) -> None:
    broken = Reader([], fail=True)
    with pytest.raises(RuntimeError):
        ba.act_unclosed(census("rec-11"), {"head": "h"}, "h", 0.0, URL, portal=Portal(), reader=broken)
    _shas, git = chain(tmp_path, "one\n\nResolves: rec-11")
    with pytest.raises(RuntimeError):
        ut.reconcile(datetime.now(timezone.utc).date(), git, broken)
    with pytest.raises(RuntimeError):
        ut.assert_closed("rec-11", broken)


def test_assert_closed_probe() -> None:
    probe = ["--assert-closed", "rec-11"]
    for status, code in (("closed", 0), ("declined", 0), ("superseded", 0), ("open", 1), ("failed", 1)):
        assert ut.main(probe, reader=Reader([rec(status=status)])) == code, status
    assert ut.main(probe, reader=Reader([])) == 1
    assert ut.main([]) == 2
    assert ut.main(probe, reader=Reader([], fail=True)) == 1


def test_reconcile_counts_each_outcome(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    shas, git = chain(tmp_path, "c0", "one\n\nResolves: rec-1, rec-2", "two\n\nResolves: rec-3, rec-4")
    rows = [rec("rec-1", "closed"), rec("rec-2"), rec("rec-3", tags=[AWAITING_PROOF_TAG]), rec("rec-4")]
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    assert ut.main(["reconcile", "--day", day], reader=Reader(rows, [alarm("rec-2")]), git=git) == 1
    out = capsys.readouterr().out
    assert f"RECONCILE day={day} named=4 closed=1 alarmed=1 awaiting_proof=1 unaccounted=1" in out
    assert f"UNACCOUNTED rec-4 {shas[2]}" in out
    assert ut.main(["reconcile", "--day", day], reader=Reader(rows, [alarm("rec-2"), alarm("rec-4")]), git=git) == 0


def test_writer_list_holds_the_assert_closed_prefix() -> None:
    fields = run(census("rec-11"), [rec()]).calls[0][1]
    argv = control_segments(fields["acceptance"])[0]
    prefixes = closure_record_gate._prefixes("ops_recommendations", "full_tier_batch_alarm")
    assert any(argv[: len(p)] == p and "--assert-closed" in p for p in prefixes)


def test_build_closeout_does_not_wait_for_closure() -> None:
    flow = (ROOT / ".claude/skills/implement/SKILL.md").read_text(encoding="utf-8")
    item5 = flow[flow.index("\n5. **Post-merge closeout") : flow.index("\n6. **Proof PR")]
    assert "WAIT" not in item5 and "does not wait" in item5
    assert "step 5's wait" not in flow[flow.index("\n6. **Proof PR") :]
    command = (ROOT / ".claude/commands/implement.md").read_text(encoding="utf-8")
    assert "does not wait for `ci.yml`'s trailer-closure job" in command
    assert "wait for `ci.yml`'s trailer-closure job to conclude" not in command
