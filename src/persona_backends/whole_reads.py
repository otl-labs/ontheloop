"""Whole-blob reads: which lines of a named input blob the model was handed, and what a result still lacks.

A contract's budget.whole_reads rows name blobs whose every non-blank line must be served by read_input mode lines before a
result carrying one of the row's verdicts is accepted. The backend feeds each served range in, and asks hold() when a
result checks as valid.
"""

from __future__ import annotations

from bisect import bisect_right
from typing import Any

RANGE_CAP = 20
DETAIL_CAP = 450
FAILURE_ID = "changes_unread"
_REMINDER = (
    "Result not accepted yet: lines of an input blob you must read in full were never read. "
    "Read each range below with read_input mode lines (a search does not count), then return your result. "
    "A result returned while any of these lines is still unread ends the run."
)


class _Blob:
    def __init__(self, name: str, text: str, headings: tuple[str, ...], verdicts: tuple[str, ...]) -> None:
        self.verdicts = verdicts
        lines = text.split("\n")
        self.name = name
        self.total = len(lines)
        self.pending = {number for number, line in enumerate(lines, 1) if line.strip()}
        self.heading_lines = [number for number, line in enumerate(lines, 1) if line.startswith(headings)]
        self.heading_text = {number: lines[number - 1] for number in self.heading_lines}

    def serve(self, start: int, end: int) -> None:
        self.pending.difference_update(range(max(start, 1), min(end, self.total) + 1))

    def unread(self) -> list[tuple[int, int]]:
        """Ranges of unserved non-blank lines; two unserved lines with nothing but blank lines between share a range."""
        ranges: list[tuple[int, int]] = []
        for number in sorted(self.pending):
            if ranges and number == ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], number)
            else:
                ranges.append((number, number))
        return ranges

    def sections(self) -> list[str]:
        """The heading of every section holding an unserved non-blank line, in blob order, each once."""
        names: list[str] = []
        for number in sorted(self.pending):
            index = bisect_right(self.heading_lines, number)
            name = self.heading_text[self.heading_lines[index - 1]] if index else f"the start of {self.name}"
            if name not in names:
                names.append(name)
        return names


class WholeReads:
    def __init__(self, rules: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...], blobs: dict[str, str]) -> None:
        self.blobs = {
            name: _Blob(name, blobs[name], headings, verdicts) for name, headings, verdicts in rules if name in blobs
        }
        self.reminded = False

    def record(self, row: dict[str, Any]) -> None:
        blob = self.blobs.get(row["blob"])
        if blob is not None:
            blob.serve(row["start"], row["end"])

    def unread(self) -> dict[str, list[tuple[int, int]]]:
        found = {name: blob.unread() for name, blob in self.blobs.items()}
        return {name: ranges for name, ranges in found.items() if ranges}

    def _held(self, verdict: str | None) -> dict[str, list[tuple[int, int]]]:
        """Unread ranges of the blobs whose row lists the verdict; with no verdict, of every blob."""
        return {n: r for n, r in self.unread().items() if verdict is None or verdict in self.blobs[n].verdicts}

    def reminder(self, verdict: str | None = None) -> str:
        lines = [_REMINDER]
        for name, ranges in self._held(verdict).items():
            shown = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in ranges[:RANGE_CAP])
            more = len(ranges) - RANGE_CAP
            if more > 0:
                shown += f" and {more} more ranges up to line {ranges[-1][1]}"
            lines.append(f"{name} lines: {shown}")
        return "\n".join(lines)

    def detail(self, verdict: str | None = None) -> str:
        parts: list[str] = []
        for name in self._held(verdict):
            blob = self.blobs[name]
            sections = blob.sections()
            head = f"{name}: {len(blob.pending)} of {blob.total} lines not read, in "
            room = DETAIL_CAP - sum(len(part) + 2 for part in parts) - len(head)
            kept: list[str] = []
            for section in sections:
                tail = f"; and {len(sections) - len(kept) - 1} more"
                if kept and len("; ".join([*kept, section])) + len(tail) > room:
                    break
                kept.append(section[: max(room - len(tail), 20)])
            left = len(sections) - len(kept)
            parts.append(head + "; ".join(kept) + (f"; and {left} more" if left else ""))
        return ". ".join(parts)[: DETAIL_CAP + 50]

    def hold(self, value: dict[str, Any] | None) -> tuple[bool, str] | None:
        """None to accept; else (ended, text): the one reminder to send, or the failure detail of a later such result."""
        if value is None or value.get("outcome") == "failure":
            return None
        verdict = value.get("verdict")
        if not isinstance(verdict, str) or not self._held(verdict):
            return None
        if self.reminded:
            return True, self.detail(verdict)
        self.reminded = True
        return False, self.reminder(verdict)
