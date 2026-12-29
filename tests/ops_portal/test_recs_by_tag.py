"""rec-7308: a tag's recs are read past the verb's 100-row page, or the read fails."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from scripts.ops_portal.recs_by_tag import recs_by_tag

_TAG = "some-tag"


class Verb:
    """recs_by_tag as the reader serves it: newest first, rows strictly past the cursor, at most 100 of them."""

    def __init__(self, count: int, tied: int = 1) -> None:
        self.stamps = {f"rec-{n:04d}": f"2026-12-20T10:00:00.{n // tied:06d}+00:00" for n in range(count)}
        self.befores: list[str] = []
        self.after_read: Callable[[int], None] = lambda reads: None

    def order(self) -> list[tuple[str, str]]:
        return sorted(((ts, rec_id) for rec_id, ts in self.stamps.items()), reverse=True)

    def named(self, verb: str, **kw: Any) -> list[dict[str, Any]]:
        assert (verb, kw["tag"], kw["status"], kw["max_rows"]) == ("recs_by_tag", _TAG, "open,failed", "100")
        assert kw["since_ts"] == kw["priority"] == kw["source"] == ""
        self.befores.append(kw["before"])
        hits = [key for key in self.order() if not kw["before"] or key < tuple(kw["before"].split("|"))]
        page = [{"id": i, "last_updated_timestamp": ts, "total": len(hits)} for ts, i in hits[:100]]
        self.after_read(len(self.befores))
        return page


def _ids(verb: Any) -> list[str]:
    return [r["id"] for r in recs_by_tag(verb, _TAG, "open,failed")]


@pytest.mark.parametrize("count, reads", [(0, 1), (1, 1), (100, 1), (101, 2), (200, 2), (250, 3)])
@pytest.mark.parametrize("tied", [1, 7])
def test_every_row_is_read_once_in_as_few_pages_as_possible(count: int, reads: int, tied: int) -> None:
    verb = Verb(count, tied)
    order = verb.order()
    assert _ids(verb) == [rec_id for _, rec_id in order]
    assert verb.befores == ["", *("|".join(order[n * 100 - 1]) for n in range(1, reads))]


def test_a_rec_updated_between_two_pages_is_not_lost() -> None:
    verb = Verb(250)

    def touch(reads: int) -> None:
        if reads == 1:
            verb.stamps["rec-0000"] = "2026-12-21T00:00:00.000000+00:00"

    verb.after_read = touch
    assert sorted(_ids(verb)) == sorted(verb.stamps)
    assert verb.befores.count("") == 2 and len(verb.befores) == 6


def test_a_read_that_stays_short_raises() -> None:
    class Stuck(Verb):
        def named(self, verb: str, **kw: Any) -> list[dict[str, Any]]:
            return super().named(verb, **{**kw, "before": ""})

    class Emptied(Verb):
        def named(self, verb: str, **kw: Any) -> list[dict[str, Any]]:
            page = super().named(verb, **kw)
            return [] if kw["before"] else page

    for verb in (Stuck(150), Emptied(150)):
        with pytest.raises(RuntimeError, match="recs_by_tag some-tag: 150 recs announced, only 100 returned"):
            _ids(verb)
        assert len(verb.befores) == 4
