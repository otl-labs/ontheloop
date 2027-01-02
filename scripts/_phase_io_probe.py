"""Throwaway measurement: where the fast tier's wall time goes, per step and per child process."""

from __future__ import annotations

import os
import resource
import subprocess
import tempfile
import threading
import time
from typing import Any

_LOCK = threading.Lock()
_ROWS: list[tuple[str, float, float, float, str]] = []
_STEP = ["start"]
_REAL = subprocess.Popen.wait


def _disk() -> dict[str, float]:
    out = {"reads": 0.0, "read_mb": 0.0, "read_ms": 0.0, "writes": 0.0, "write_mb": 0.0, "write_ms": 0.0, "busy_ms": 0.0}
    for line in open("/proc/diskstats", encoding="ascii"):
        f = line.split()
        if not f[2].startswith(("sd", "nvme", "vd")) or not os.path.exists(f"/sys/block/{f[2]}"):
            continue
        for key, val in zip(
            out, (int(f[3]), int(f[5]) / 2048, int(f[6]), int(f[7]), int(f[9]) / 2048, int(f[10]), int(f[12])), strict=True
        ):
            out[key] += val
    return out


def _mem() -> str:
    want = ("MemFree", "Cached", "Dirty", "Writeback")
    rows = dict(line.split(":") for line in open("/proc/meminfo", encoding="ascii"))
    return " ".join(f"{k}={int(rows[k].split()[0]) // 1024}MB" for k in want)


def _psi() -> float:
    try:
        return int(open("/proc/pressure/io", encoding="ascii").readline().rsplit("total=", 1)[1]) / 1e6
    except OSError:
        return -1.0


def _child_cpu() -> float:
    use = resource.getrusage(resource.RUSAGE_CHILDREN)
    return use.ru_utime + use.ru_stime


def _net() -> float:
    rows = [line.split() for line in open("/proc/net/dev", encoding="ascii") if ":" in line and "lo:" not in line]
    return sum(int(r[1]) + int(r[9]) for r in rows) / 1024


class Step:
    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self) -> Step:
        _STEP[0] = self.name
        if self.name == "validate_verification_registry":
            os.environ["PYTEST_ADDOPTS"] = "--durations=6"
        self.t, self.d, self.p, self.m = time.monotonic(), _disk(), _psi(), _mem()
        self.cpu = sum(resource.getrusage(w).ru_utime + resource.getrusage(w).ru_stime for w in (-1, 0))
        return self

    def __exit__(self, *_exc: Any) -> None:
        wall, d = time.monotonic() - self.t, _disk()
        if self.name == "validate_verification_registry":
            os.environ.pop("PYTEST_ADDOPTS", None)
        cpu = sum(resource.getrusage(w).ru_utime + resource.getrusage(w).ru_stime for w in (-1, 0)) - self.cpu
        if wall >= 0.3:
            delta = " ".join(f"{k}={d[k] - self.d[k]:.0f}" for k in d)
            print(
                f"PROBE step {self.name} wall={wall:.1f} cpu={cpu:.1f} iowait={_psi() - self.p:.1f} {delta} {self.m}",
                flush=True,
            )


def install() -> None:
    real_init = subprocess.Popen.__init__

    def init(self: Any, *a: Any, **k: Any) -> None:
        self._probe_t, self._probe_c, self._probe_n = time.monotonic(), _child_cpu(), _net()
        real_init(self, *a, **k)

    def communicate(self: Any, *a: Any, **k: Any) -> Any:
        result = real_comm(self, *a, **k)
        wall = time.monotonic() - self._probe_t
        if wall >= 0.25:
            with _LOCK:
                _ROWS.append((_STEP[0], _net() - self._probe_n, wall, _child_cpu() - self._probe_c, str(self.args)[:170]))
                text = str(result[0] or "")
                if "slowest" in text and _STEP[0].startswith(("validate_verification", "experiment")):
                    for line in text[text.index("slowest") :].splitlines()[1:7]:
                        print(f"PROBE slowest {_STEP[0]} {line[:170]}")
        return result

    real_comm = subprocess.Popen.communicate
    subprocess.Popen.__init__ = init  # type: ignore[method-assign]
    subprocess.Popen.communicate = communicate  # type: ignore[method-assign]


def _flush(title: str) -> None:
    for step, net, wall, cpu, args in _ROWS:
        print(f"PROBE child [{title}] {step} wall={wall:.2f} cpu={cpu:.2f} net_kb={net:.0f} {args}")
    _ROWS.clear()


def _cold() -> None:
    subprocess.run(["sudo", "-n", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"], check=False)


def experiments() -> None:
    from scripts.checks.verification.validate_verification_registry import validate_verification_registry as check

    _flush("natural")
    os.environ["PYTEST_ADDOPTS"] = "--durations=6"
    subprocess.run(
        ["sh", "-c", "lscpu | grep 'Model name'; lsblk -o NAME,SIZE,ROTA,TYPE,MOUNTPOINT,SCHED; df -h / /tmp /dev/shm"]
    )

    def go(title: str, tmp: str | None, prepare: Any = None) -> None:
        if prepare is not None:
            with Step(f"prepare:{title}"):
                prepare()
        _ROWS.clear()
        old = tempfile.tempdir
        env = os.environ.get("TMPDIR")
        tempfile.tempdir = tmp or old
        if tmp:
            os.environ["TMPDIR"] = tmp
        try:
            with Step(f"experiment:{title}"):
                check([])
        finally:
            tempfile.tempdir = old
            os.environ.pop("TMPDIR", None)
            if env is not None:
                os.environ["TMPDIR"] = env
        _flush(title)

    go("warm-disk", None)
    go("warm-shm", "/dev/shm")
    go("cold-disk", None, _cold)
