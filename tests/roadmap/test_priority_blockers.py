"""The blockers read between now and a priority rec (rec-6242)."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from scripts.roadmap import priority_blockers
from tests.fixtures.recs_by_tag_page import recs_by_tag_page

TODAY = date(2026, 12, 22)


class FakeReader:
    def __init__(self, *rows: dict, page: int = 100) -> None:
        self.rows = {r["id"]: r for r in rows}
        self.page = page
        self.calls: list[tuple[str, dict]] = []

    def named(self, verb: str, **params: Any) -> list[dict]:
        self.calls.append((verb, params))
        if verb == "recs_by_ids":
            return [self.rows[i] for i in params["ids"].split(",") if i in self.rows]
        assert verb == "recs_by_tag"
        return recs_by_tag_page(self.rows.values(), params, cap=self.page)


def _rec(
    rec_id: str,
    deps: list[str] | None = None,
    status: str = "open",
    tags: list[str] | None = None,
    context: str = "The problem.",
) -> dict:
    return {
        "id": rec_id,
        "title": f"title of {rec_id}",
        "priority": "Medium",
        "status": status,
        "dependencies": deps,
        "tags": tags,
        "context": context,
        "created_timestamp": "2026-12-12T10:00:00+00:00",
        "last_updated_timestamp": "2026-12-20T10:00:00+00:00",
    }


def _paused(rec_id: str, review: str, *extra: str, reason: str = "waits") -> dict:
    return _rec(
        rec_id,
        tags=["paused", f"pause-review-{review}", *extra],
        context=f"The problem.\nPAUSED 2026-12-01, review {review}: {reason}",
    )


def _run(reader: FakeReader, *argv: str) -> int:
    return priority_blockers.main(list(argv), reader=reader, today=TODAY)


def test_paused_transitive_blocker_of_a_priority_rec_is_listed(capsys) -> None:
    reader = FakeReader(
        _rec("rec-1", ["rec-2"]),
        _rec("rec-2", ["rec-3"], tags=["ws-docs-team"]),
        _paused("rec-3", "2027-01-29", reason="behind other work"),
    )
    assert _run(reader, "rec-1") == 0
    out = capsys.readouterr().out
    assert "rec-1 -> rec-2 -> rec-3" in out
    third = out[out.index("rec-3 [") :]
    assert "title of rec-3" in third and "behind other work" in third and "review 2027-01-29" in third
    assert "NO OWNER" in third and "filed 10d ago" in third and "touched 2d ago" in third
    assert "ws-docs-team" in out and "not paused" in out
    assert [verb for verb, _ in reader.calls] == ["recs_by_ids"] * 3


def test_only_closed_satisfies_an_edge_and_a_cycle_prints_once(capsys) -> None:
    reader = FakeReader(
        _rec("rec-1", ["rec-2", "rec-4", "rec-5", "rec-9"]),
        _rec("rec-2", ["rec-3"]),
        _rec("rec-3", ["rec-2", "rec-1"]),
        _rec("rec-4", ["rec-7"], status="closed"),
        _rec("rec-5", ["rec-8"], status="superseded"),
        _rec("rec-7"),
        _rec("rec-8"),
    )
    assert _run(reader, "rec-1", "--json") == 0
    record = json.loads(capsys.readouterr().out)
    found = {b["id"]: b["state"] for b in record["blockers"]}
    assert found == {"rec-2": "open", "rec-3": "open", "rec-5": "UNSATISFIED", "rec-9": "MISSING"}
    assert [b["id"] for b in record["blockers"]].count("rec-2") == 1


def test_a_named_rec_that_blocks_another_named_rec_is_listed_and_a_missing_one_is_named(capsys) -> None:
    reader = FakeReader(_rec("rec-1", ["rec-2"]), _rec("rec-2"))
    assert _run(reader, "rec-1", "rec-2", "rec-9") == 0
    out = capsys.readouterr().out
    assert "rec-1 -> rec-2" in out and "rec-9" in out and "MISSING" in out


def test_a_named_rec_that_is_not_open_is_said_so(capsys) -> None:
    assert _run(FakeReader(_rec("rec-1", status="closed")), "rec-1") == 0
    assert "rec-1 is closed (named; not open)" in capsys.readouterr().out


def test_each_level_is_read_in_batches_of_50(capsys) -> None:
    deps = [f"rec-{n}" for n in range(100, 160)]
    reader = FakeReader(_rec("rec-1", deps), *(_rec(d) for d in deps))
    assert _run(reader, "rec-1") == 0
    assert [len(p["ids"].split(",")) for _, p in reader.calls] == [1, 50, 10]
    capsys.readouterr()


def test_a_due_pause_is_listed_until_raised_then_counted(capsys) -> None:
    reader = FakeReader(
        _paused("rec-1", "2027-01-29", reason="later"),
        _paused("rec-2", "2026-12-22", reason="due now"),
        _paused("rec-3", "2026-12-01", "pause-raised", reason="asked already"),
        _rec("rec-4", tags=["paused"]),
        page=2,
    )
    assert _run(reader, "--paused") == 0
    out = capsys.readouterr().out
    assert out.index("rec-2 [") < out.index("rec-1 [")
    assert "due now" in out and "later" in out and "MALFORMED" in out
    assert "rec-3 [" not in out and "1 due pause(s) already raised" in out
    assert [verb for verb, _ in reader.calls].count("recs_by_tag") == 2


def test_paused_reads_through_the_shared_helper(capsys) -> None:
    class Moving(FakeReader):
        """One paused rec is updated between the first page and the second, and so moves ahead of the cursor."""

        def named(self, verb: str, **params: Any) -> list[dict]:
            page = super().named(verb, **params)
            if len(self.calls) == 1:
                self.rows["rec-100"]["last_updated_timestamp"] = "2026-12-21T10:00:00+00:00"
            return page

    class Short(FakeReader):
        def named(self, verb: str, **params: Any) -> list[dict]:
            page = super().named(verb, **params)
            return [{**r, "total": r["total"] + 1} for r in page] if verb == "recs_by_tag" else page

    rows = [_paused(f"rec-{n}", "2027-01-29") for n in range(100, 250)]
    assert _run(Moving(*rows), "--paused", "--json") == 0
    assert [e["id"] for e in json.loads(capsys.readouterr().out)["paused"]] == [r["id"] for r in rows]
    assert _run(Short(*rows), "--paused") == 1
    out = capsys.readouterr().out
    assert "UNAVAILABLE" in out and "151 recs announced, only 150 returned" in out and "rec-100" not in out


def test_an_unreadable_reader_is_unavailable_never_empty(capsys) -> None:
    class Down:
        def named(self, verb: str, **params: Any) -> list[dict]:
            raise RuntimeError("reader down")

    for argv in (["rec-1"], ["--paused"], ["--paused", "--json"]):
        assert priority_blockers.main(argv, reader=Down()) == 1
        out = capsys.readouterr().out
        assert "UNAVAILABLE" in out and "reader down" in out and "no open" not in out


def test_a_missing_blocker_and_an_unreadable_stamp_are_printed_as_such(capsys) -> None:
    reader = FakeReader(_rec("rec-1", ["rec-2", "rec-9"]), _rec("rec-2") | {"created_timestamp": None})
    assert _run(reader, "rec-1") == 0
    out = capsys.readouterr().out
    assert "rec-9 MISSING (the reader does not return it)" in out and "filed ? ago" in out


def test_a_tag_hit_the_id_read_does_not_return_is_unavailable(capsys) -> None:
    class Partial(FakeReader):
        def named(self, verb: str, **params: Any) -> list[dict]:
            return [] if verb == "recs_by_ids" else super().named(verb, **params)

    assert _run(Partial(_paused("rec-1", "2027-01-29")), "--paused") == 1
    assert "UNAVAILABLE: recs_by_ids did not return rec-1" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [[], ["not-a-rec"]])
def test_no_id_and_a_bad_id_are_usage_errors(argv: list[str], capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        priority_blockers.main(argv, reader=FakeReader())
    assert stop.value.code == 2
    capsys.readouterr()
