"""How fast this runner is: two fixed pieces of pure-Python work, timed (rec-7765).

The reading is recorded beside a fast-tier run's elapsed time and decides nothing. The work never reads a repository
file, so it is the same on every branch. VERSION names the work: any change to either piece of work, the repeat count or
the timing raises it, so readings of different work are never compared.
"""

from __future__ import annotations

import ast
import gc
import os
import platform
import time
from collections.abc import Callable
from pathlib import Path

VERSION = 1
_SAMPLES = 5
_LOOP_ROUNDS = 100_000
_LOOP_KEYS = 4096
_FUNCTIONS = 200
_CPUINFO = Path("/proc/cpuinfo")


def _loop() -> int:
    table: dict[int, int] = {}
    total = 0
    for index in range(_LOOP_ROUNDS):
        total = (total + index * 31 + 7) % 1_000_003
        table[index % _LOOP_KEYS] = total
    return total + sum(table.values())


def _source() -> str:
    return "".join(
        f"def function_{index}(left, right=1):\n"
        f"    value = left * {index} + right\n"
        "    return [value, left, right] if value else {'value': value}\n\n\n"
        for index in range(_FUNCTIONS)
    )


def _parse(source: str) -> None:
    for _node in ast.walk(ast.parse(source)):
        pass


def _samples(work: Callable[[], object]) -> list[float]:
    durations = []
    for _ in range(_SAMPLES):
        start = time.perf_counter()
        work()
        durations.append(round((time.perf_counter() - start) * 1000, 3))
    return durations


def _cpu_model() -> str | None:
    try:
        lines = _CPUINFO.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    return next((line.partition(":")[2].strip() for line in lines if line.startswith("model name")), None)


def measure() -> dict | None:
    """The reading, or None when the gauge itself failed. Never raises an Exception to the caller."""
    try:
        source = _source()
        collecting = gc.isenabled()
        gc.disable()
        try:
            loop_ms = _samples(_loop)
            parse_ms = _samples(lambda: _parse(source))
        finally:
            if collecting:
                gc.enable()
        return {
            "version": VERSION,
            "loop_ms": loop_ms,
            "parse_ms": parse_ms,
            "cpu_model": _cpu_model(),
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
        }
    except Exception as exc:  # noqa: BLE001 -- Decision 55: an observability reading never decides a gate
        print(f"Runner speed: gauge failed -- loud skip (Decision 55): {exc!r}")
        return None
