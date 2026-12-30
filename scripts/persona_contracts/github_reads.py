"""GitHub GET helpers for one comparison: ask each path once, and ask a few paths at a time. Standard library only."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

Item = TypeVar("Item")
Result = TypeVar("Result")
WORKERS = 4  # four read-only GETs at a time stays under GitHub's published 900 points a minute


def read_once(get: Callable[[str], tuple[int, bytes]]) -> Callable[[str], tuple[int, bytes]]:
    """*get* answering a repeated path from memory; a non-200 is never kept, and two threads asking one path ask once."""
    memory: dict[str, tuple[int, bytes]] = {}
    locks: dict[str, threading.Lock] = {}
    guard = threading.Lock()

    def read(path: str) -> tuple[int, bytes]:
        with guard:
            lock = locks.setdefault(path, threading.Lock())
        with lock:
            if path in memory:
                return memory[path]
            answer = get(path)
            if answer[0] == 200:
                memory[path] = answer
            return answer

    return read


def each(fn: Callable[[Item], Result], items: Iterable[Item], workers: int = WORKERS) -> list[Any]:
    """fn over items on a small thread pool, results in input order, the first error raised as it is."""
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        return list(pool.map(fn, items))
    finally:
        pool.shutdown(cancel_futures=True)
