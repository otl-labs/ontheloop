"""Pauses written on recs (rec-6242): the pause shape, the three moves, and the CLI actions."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from typing import Any

import pytest

from scripts.ops_portal import cli, rec_pause

TODAY = date(2026, 12, 22)


class FakeWarehouse:
    def __init__(self, *rows: dict) -> None:
        self.rows = {r["id"]: r for r in rows}
        self.writes: list[tuple[str, dict]] = []
        self.fail_on: str | None = None
        self.drop_writes = False

    def named(self, verb: str, **params: Any) -> list[dict]:
        assert verb == "recs_by_ids"
        return [dict(self.rows[i]) for i in params["ids"].split(",") if i in self.rows]

    def update_rec(self, rec_id: str, updates: dict, profile: str | None = None) -> bool:
        if rec_id == self.fail_on:
            raise RuntimeError("writer down")
        self.writes.append((rec_id, updates))
        if not self.drop_writes:
            self.rows[rec_id] = {**self.rows[rec_id], **updates}
        return True


def _rec(rec_id: str, tags: list[str] | None = None, status: str = "open", context: str = "The problem.") -> dict:
    return {"id": rec_id, "status": status, "tags": tags, "context": context}


def _pause(wh: FakeWarehouse, ids: list[str], review_by: str = "2027-01-29", reason: str = "waits") -> int:
    return rec_pause.pause(ids, review_by, reason, update_rec=wh.update_rec, reader=wh, today=TODAY)


@pytest.mark.parametrize(
    ("ids", "review_by", "reason"),
    [
        (["rec-1", "rec-9"], "2027-01-29", "waits"),
        (["rec-1", "rec-2"], "2027-01-29", "waits"),
        (["rec-1", "nope"], "2027-01-29", "waits"),
        ([], "2027-01-29", "waits"),
        (["rec-1"], "2026-12-22", "waits"),
        (["rec-1"], "2027-03-23", "waits"),
        (["rec-1"], "next month", "waits"),
        (["rec-1"], "2027-01-29", "  "),
        (["rec-1"], "2027-01-29", "two\nlines"),
    ],
)
def test_a_refused_id_date_or_reason_writes_nothing(ids: list[str], review_by: str, reason: str, capsys) -> None:
    wh = FakeWarehouse(_rec("rec-1"), _rec("rec-2", status="closed"))
    assert _pause(wh, ids, review_by, reason) == 1
    assert wh.writes == []
    assert "ERROR" in capsys.readouterr().err


def test_the_cap_itself_is_accepted() -> None:
    wh = FakeWarehouse(_rec("rec-1"))
    assert _pause(wh, ["rec-1"], "2027-03-22") == 0


def test_every_move_keeps_other_tags_and_reads_back(capsys) -> None:
    wh = FakeWarehouse(_rec("rec-1", ["b-tag", "a-tag"]), _rec("rec-2", ["paused", "pause-review-2027-01-02", "x", "paused"]))
    assert _pause(wh, ["rec-1", "rec-2"], reason="behind the persona work") == 0
    assert wh.rows["rec-1"]["tags"] == ["b-tag", "a-tag", "paused", "pause-review-2027-01-29"]
    assert wh.rows["rec-2"]["tags"] == ["x", "paused", "pause-review-2027-01-29"]
    assert wh.rows["rec-1"]["context"] == "The problem.\nPAUSED 2026-12-22, review 2027-01-29: behind the persona work"
    pause = rec_pause.parse(wh.rows["rec-1"])
    assert pause is not None and (pause.review_by, pause.reason, pause.malformed) == (
        date(2027, 1, 29),
        "behind the persona work",
        False,
    )
    assert rec_pause.resume(["rec-1"], update_rec=wh.update_rec, reader=wh) == 0
    assert wh.rows["rec-1"]["tags"] == ["b-tag", "a-tag"]
    assert wh.rows["rec-1"]["context"] == "The problem."
    assert rec_pause.parse(wh.rows["rec-1"]) is None
    assert rec_pause.resume(["rec-1"], update_rec=wh.update_rec, reader=wh) == 1
    assert "not paused" in capsys.readouterr().err


def test_a_failed_write_or_read_back_names_written_and_not_written(capsys) -> None:
    wh = FakeWarehouse(_rec("rec-1"), _rec("rec-2"), _rec("rec-3"))
    wh.fail_on = "rec-2"
    assert _pause(wh, ["rec-1", "rec-2", "rec-3"]) == 1
    err = capsys.readouterr().err
    assert "written: rec-1;" in err and "not written: rec-2, rec-3" in err
    wh = FakeWarehouse(_rec("rec-1"))
    wh.drop_writes = True
    assert _pause(wh, ["rec-1"]) == 1
    err = capsys.readouterr().err
    assert "read-back" in err and "rec-1 was written but not verified" in err and "not written: none" in err


def test_a_recs_own_paused_line_survives_both_moves() -> None:
    wh = FakeWarehouse(_rec("rec-1", context="PAUSED runs are never resumed.\nMore."))
    assert _pause(wh, ["rec-1"]) == 0
    assert rec_pause.resume(["rec-1"], update_rec=wh.update_rec, reader=wh) == 0
    assert wh.rows["rec-1"]["context"] == "PAUSED runs are never resumed.\nMore."


def test_a_new_date_or_a_resume_clears_raised() -> None:
    wh = FakeWarehouse(_rec("rec-1", ["paused", "pause-review-2026-12-22", "keep"]), _rec("rec-2"))
    move = {"update_rec": wh.update_rec, "reader": wh}
    assert rec_pause.raise_(["rec-2"], today=TODAY, **move) == 1
    assert rec_pause.raise_(["rec-1"], today=date(2026, 12, 21), **move) == 1
    assert wh.writes == []
    assert rec_pause.raise_(["rec-1"], today=TODAY, **move) == 0
    assert rec_pause.parse(wh.rows["rec-1"]).raised
    assert _pause(wh, ["rec-1"]) == 0
    assert wh.rows["rec-1"]["tags"] == ["keep", "paused", "pause-review-2027-01-29"]
    wh.rows["rec-1"]["tags"].append("pause-raised")
    assert rec_pause.resume(["rec-1"], **move) == 0
    assert wh.rows["rec-1"]["tags"] == ["keep"]


@pytest.mark.parametrize(
    "tags",
    [["paused"], ["paused", "pause-review-2027-01-01", "pause-review-2027-02-01"], ["paused", "pause-review-soon"]],
)
def test_a_malformed_pause_is_marked_and_repaired(tags: list[str]) -> None:
    wh = FakeWarehouse(_rec("rec-1", tags))
    assert rec_pause.parse(wh.rows["rec-1"]).malformed
    assert rec_pause.raise_(["rec-1"], update_rec=wh.update_rec, reader=wh, today=TODAY) == 1
    assert _pause(wh, ["rec-1"]) == 0
    assert not rec_pause.parse(wh.rows["rec-1"]).malformed


def test_cli_actions_dispatch(monkeypatch, capsys) -> None:
    wh = FakeWarehouse(_rec("rec-1"), _rec("rec-2"))
    monkeypatch.setattr("scripts.ops_data_portal.update_rec", wh.update_rec)
    monkeypatch.setattr(rec_pause, "make_reader", lambda profile=None: wh)
    monkeypatch.setattr(rec_pause, "_today", lambda: TODAY)

    assert cli.main(["--pause-rec", "rec-1,rec-2", "--review-by", "2027-01-29"]) == 1
    assert cli.main(["--pause-rec", "rec-1", "--pause-reason", "waits"]) == 1
    assert cli.main(["--resume-rec", "rec-1", "--pause-reason", "waits"]) == 1
    assert cli.main(["--sync", "--review-by", "2027-01-29"]) == 1
    assert cli.main(["--resume-rec", "rec-1", "--status", "open"]) == 1
    assert cli.main(["--raise-pause", "rec-1", "--tags", "x"]) == 1
    assert wh.writes == []
    assert cli.main(["--pause-rec", "rec-1,rec-2", "--review-by", "2027-01-29", "--pause-reason", "waits"]) == 0
    assert cli.main(["--raise-pause", "rec-1"]) == 1
    monkeypatch.setattr(rec_pause, "_today", lambda: date(2027, 1, 29))
    assert cli.main(["--raise-pause", "rec-1"]) == 0
    assert cli.main(["--resume-rec", "rec-2"]) == 0
    assert [w[0] for w in wh.writes] == ["rec-1", "rec-2", "rec-1", "rec-2"]
    capsys.readouterr()


def test_today_is_the_utc_date_and_other_actions_are_left_to_the_cli() -> None:
    assert rec_pause._today() == datetime.now(timezone.utc).date()
    args = argparse.Namespace(pause_rec=None, resume_rec=None, raise_pause=None, review_by=None, pause_reason=None)
    assert rec_pause.dispatch(args, lambda *a, **k: True, ()) is None
