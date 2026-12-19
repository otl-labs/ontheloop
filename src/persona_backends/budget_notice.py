"""The wrap-up notice for a contract with budget.wrap_up: a runtime message near the turn limit, then tool refusals.

Stdlib only. Only a user-role message is a runtime notice; the backend appends it after a tool turn's tool messages.
"""

from __future__ import annotations

from typing import Any

NOTICE = "Runtime notice: {left} of {max} turns remain. Stop reading and return your result now."
REFUSAL = "refused: the turn budget's reserve is reached; return your result now."


class WrapUp:
    def __init__(self, max_turns: int, notice_turns_left: int, stop_tools_turns_left: int) -> None:
        self.max_turns = max_turns
        self.notice_at = notice_turns_left
        self.stop_at = stop_tools_turns_left
        self.notice_turn: int | None = None
        self.turns_used_at_notice: int | None = None
        self.tool_calls_refused = 0
        self.result_after_notice = False

    def left(self, turns_used: int) -> int:
        return self.max_turns - turns_used

    def refusing(self, turns_used: int) -> bool:
        return self.left(turns_used) <= self.stop_at

    def refused(self, count: int = 1) -> None:
        self.tool_calls_refused += count

    def after(self, turns_used: int, turn: int) -> dict[str, str] | None:
        """The user message to append after a tool turn, or None."""
        left = self.left(turns_used)
        if left > self.notice_at:
            return None
        if self.notice_turn is None:
            self.notice_turn, self.turns_used_at_notice = turn, turns_used
        elif left > self.stop_at:
            return None
        return {"role": "user", "content": NOTICE.format(left=max(left, 0), max=self.max_turns)}

    def marker(self, returned: bool) -> dict[str, Any]:
        self.result_after_notice = returned and self.notice_turn is not None
        return {
            "notice_turn": self.notice_turn,
            "turns_used_at_notice": self.turns_used_at_notice,
            "tool_calls_refused": self.tool_calls_refused,
            "result_after_notice": self.result_after_notice,
        }
