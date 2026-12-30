"""Read-once GETs and the small ordered thread pool of one comparison (rec-6636)."""

from __future__ import annotations

import threading
import time

import pytest

from scripts.persona_contracts.github_reads import each, read_once


def test_read_once_and_each_keep_answers_order_and_errors() -> None:
    calls: list[str] = []
    lock = threading.Lock()

    def get(path: str) -> tuple[int, bytes]:
        with lock:
            calls.append(path)
        time.sleep(0.01)
        return (404 if path == "/gone" else 200), path.encode()

    read = read_once(get)
    assert each(read, ["/a", "/b", "/a", "/a", "/b"]) == [(200, b"/a"), (200, b"/b"), (200, b"/a"), (200, b"/a"), (200, b"/b")]
    assert sorted(calls) == ["/a", "/b"]
    assert read("/gone")[0] == 404 and read("/gone")[0] == 404 and calls.count("/gone") == 2

    def slow_then_fast(n: int) -> int:
        time.sleep(0.02 if n == 0 else 0)
        return n * 10

    assert each(slow_then_fast, range(6)) == [0, 10, 20, 30, 40, 50] and each(slow_then_fast, []) == []

    def fail(n: int) -> int:
        if n == 2:
            raise KeyError("two")
        return n

    with pytest.raises(KeyError, match="two"):
        each(fail, range(5))
