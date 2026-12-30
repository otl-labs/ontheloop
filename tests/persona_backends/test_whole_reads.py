from src.persona_backends.whole_reads import DETAIL_CAP, RANGE_CAP, WholeReads

TEXT = "top\ndiff --git a/x b/x\n+one\n\n   \n+two\nmoved unchanged: p/ -> q/ (2 files)\ndiff --git a/y b/y\n-three\n"
RULES = (("diff", ("diff --git ", "moved unchanged: "), ("PROCEED",)),)


def _tracker(text: str = TEXT) -> WholeReads:
    return WholeReads(RULES, {"diff": text, "other": "never needed"})


def _serve(tracker: WholeReads, start: int, end: int, blob: str = "diff") -> None:
    tracker.record({"blob": blob, "start": start, "end": end})


def test_nothing_served_leaves_every_non_blank_line_in_ranges_split_at_blank_lines():
    assert _tracker().unread() == {"diff": [(1, 3), (6, 9)]}


def test_served_ranges_merge_and_blank_lines_need_no_read():
    tracker = _tracker()
    _serve(tracker, 1, 3)
    _serve(tracker, 6, 7)
    assert tracker.unread() == {"diff": [(8, 9)]}
    _serve(tracker, 8, 400)
    assert tracker.unread() == {}


def test_a_row_for_another_blob_changes_nothing():
    tracker = _tracker()
    _serve(tracker, 1, 9, blob="other")
    assert tracker.unread() == {"diff": [(1, 3), (6, 9)]}


def test_a_blob_missing_from_the_input_needs_no_read():
    assert WholeReads(RULES, {}).unread() == {}


def test_reminder_lists_ranges_and_caps_the_list():
    tracker = _tracker()
    _serve(tracker, 2, 2)
    text = tracker.reminder()
    assert "diff lines: 1, 3, 6-9" in text and "a search does not count" in text
    many = _tracker("\n\n".join(f"line {i}" for i in range(RANGE_CAP + 5)))
    last = (RANGE_CAP + 5) * 2 - 1
    assert many.reminder().endswith(f"and 5 more ranges up to line {last}")


def test_detail_names_each_section_with_an_unread_line_once():
    tracker = _tracker()
    _serve(tracker, 2, 6)
    detail = tracker.detail()
    assert detail.startswith("diff: 4 of 10 lines not read, in the start of diff; moved unchanged: p/ -> q/")
    assert detail.endswith("diff --git a/y b/y") and "a/x b/x" not in detail


def test_detail_stays_short_and_counts_what_it_leaves_out():
    text = "\n".join(f"diff --git a/some/long/path/file_{i}.py b/some/long/path/file_{i}.py\n+x" for i in range(40))
    detail = _tracker(text).detail()
    assert len(detail) <= DETAIL_CAP
    shown = detail.count("diff --git ")
    assert 1 <= shown < 40 and detail.endswith(f"; and {40 - shown} more")
    huge = _tracker("diff --git a/" + "p" * 2000 + "\n+x")
    assert len(huge.detail()) <= DETAIL_CAP


def test_hold_reminds_once_then_ends_and_accepts_a_failure_or_a_fully_read_blob():
    tracker = _tracker()
    success = {"outcome": "success", "verdict": "PROCEED"}
    assert tracker.hold({"outcome": "success", "verdict": "REVISE"}) is None
    assert tracker.hold(None) is None
    assert tracker.hold({"outcome": "failure", "failure": "input_unusable", "detail": "d"}) is None
    first = tracker.hold(success)
    assert first is not None and first[0] is False and first[1] == tracker.reminder("PROCEED")
    second = tracker.hold(success)
    assert second is not None and second[0] is True and second[1] == tracker.detail()
    _serve(tracker, 1, 9)
    assert tracker.hold(success) is None
