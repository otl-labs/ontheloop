"""Extract-subprocess double for tests/personas/test_egress_launcher.py (kept apart to hold that file under its SLOC cap)."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any


class FakeExtract:
    created: list["FakeExtract"] = []
    returncode_for_wait = 0
    block = False

    def __init__(self, argv: list[str], **kwargs: Any) -> None:
        self.argv, self.kwargs, self.written, self.closed = argv, kwargs, [], False
        self.killed = threading.Event()
        self.stdin = self
        self.write, self.kill = self.written.append, self.killed.set
        self.close = lambda: setattr(self, "closed", True)
        FakeExtract.created.append(self)
        if not FakeExtract.block:
            os.mkdir(Path(kwargs["cwd"]) / "head")

    def poll(self) -> int | None:
        return None if FakeExtract.block and not self.killed.is_set() else 0

    def wait(self) -> int:
        if FakeExtract.block:
            self.killed.wait(5)
            return -9
        ORDER.append("extract")
        return FakeExtract.returncode_for_wait


ORDER: list[str] = []
