from src.persona_backends import budget_notice
from src.persona_backends.budget_notice import WrapUp


def test_notice_then_refusals_then_marker():
    wrap = WrapUp(10, 4, 2)
    assert [wrap.after(used, used) for used in (3, 5)] == [None, None]
    first = wrap.after(6, 6)
    assert first == {"role": "user", "content": budget_notice.NOTICE.format(left=4, max=10)}
    assert wrap.after(7, 7) is None
    assert not wrap.refusing(7) and wrap.refusing(8)
    wrap.refused()
    again = wrap.after(8, 8)
    assert again is not None and "2 of 10" in again["content"]
    assert wrap.marker(True) == {
        "notice_turn": 6,
        "turns_used_at_notice": 6,
        "tool_calls_refused": 1,
        "result_after_notice": True,
    }


def test_marker_without_a_notice_has_no_result_after_notice():
    marker = WrapUp(10, 4, 2).marker(True)
    assert marker["notice_turn"] is None and marker["result_after_notice"] is False
    wrap = WrapUp(10, 4, 2)
    wrap.after(7, 7)
    assert wrap.marker(False)["result_after_notice"] is False
