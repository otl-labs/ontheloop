"""TEMPORARY rec-6574 diagnosis: sample a hosted runner from outside the job and post to a check run. Never merged."""

import ctypes
import glob
import json
import os
import re
import subprocess
import time
import urllib.request

TOKEN = os.environ["DIAG_TOKEN"]
REPO = os.environ["DIAG_REPO"]
SHA = os.environ["DIAG_SHA"]
NAME = os.environ["DIAG_NAME"]
START = time.time()
HISTORY: list[str] = []


def sh(cmd: str, timeout: int = 15) -> str:
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as exc:
        return f"<{type(exc).__name__}>"


def api(method: str, path: str, body: dict) -> dict:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        data=json.dumps(body).encode(),
        method=method,
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def read(path: str) -> str:
    try:
        with open(path) as fh:
            return fh.read()
    except OSError:
        return ""


def procs() -> tuple[list[tuple], list[str]]:
    rows, stuck = [], []
    for stat in glob.glob("/proc/[0-9]*/stat"):
        txt = read(stat)
        if not txt:
            continue
        pid = stat.split("/")[2]
        comm = txt[txt.index("(") + 1 : txt.rindex(")")]
        rest = txt[txt.rindex(")") + 2 :].split()
        rows.append((int(rest[21]) * 4096, int(rest[11]) + int(rest[12]), pid, comm, rest[0]))
        if rest[0] == "D":
            stack = " < ".join(re.sub(r"\[.*?\] |\+.*", "", s) for s in read(f"/proc/{pid}/stack").splitlines()[:8])
            stuck.append(f"{comm}/{pid}: {stack}")
    return rows, stuck


def worker() -> str:
    pid = sh("pgrep -f Runner.Worker | head -1").strip()
    if not pid:
        return "no worker"
    out = []
    for task in glob.glob(f"/proc/{pid}/task/*"):
        txt = read(task + "/stat")
        if not txt:
            continue
        rest = txt[txt.rindex(")") + 2 :].split()
        top = read(task + "/stack").splitlines()[:1]
        out.append((int(rest[11]) + int(rest[12]), rest[0], txt[txt.index("(") + 1 : txt.rindex(")")], "".join(top)[:60]))
    out.sort(reverse=True)
    return "; ".join(f"{c} {s} cpu={t} {k}" for t, s, c, k in out[:4])


prev: dict[str, int] = {}


def sample() -> str:
    mem = {k: int(v.split()[0]) // 1024 for k, v in (ln.split(":") for ln in read("/proc/meminfo").splitlines())}
    rows, stuck = procs()
    global prev
    hot = sorted(((c - prev.get(p, c), n, p) for _, c, p, n, _ in rows), reverse=True)[:4]
    prev = {p: c for _, c, p, _, _ in rows}
    by_comm: dict[str, list[int]] = {}
    for rss, _, _, comm, _ in rows:
        by_comm.setdefault(comm, []).append(rss >> 20)
    big = sorted(((sum(v), len(v), k) for k, v in by_comm.items()), reverse=True)[:6]
    psi = " ".join(f"{k}={read('/proc/pressure/' + k).split('avg60=')[1].split()[0]}" for k in ("cpu", "memory", "io"))
    line = (
        f"t={(time.time() - START) / 60:.1f}m avail={mem['MemAvailable']} free={mem['MemFree']} cached={mem['Cached']} "
        f"anon={mem['AnonPages']} slab={mem['Slab']} sunrecl={mem['SUnreclaim']} shmem={mem['Shmem']} dirty={mem['Dirty']} "
        f"swapfree={mem['SwapFree']}/{mem['SwapTotal']} load={read('/proc/loadavg').split()[0]} nproc={len(rows)} psi60[{psi}] "
        f"rss={[(k, n, m) for m, n, k in big]} hot={hot}"
    )
    if stuck:
        line += "\n   D: " + " | ".join(stuck[:5])
    return line


def main() -> None:
    ctypes.CDLL("libc.so.6").mlockall(3)
    head = "\n".join([sh("uname -r"), sh("lscpu | grep -E 'Model name|^CPU\\(s\\)'"), sh("free -m"), sh("swapon --show"), sh("df -h / /mnt")])
    run = api("POST", "check-runs", {"name": NAME, "head_sha": SHA, "status": "in_progress"})
    n = 0
    while time.time() - START < 100 * 60:
        try:
            HISTORY.append(sample())
        except Exception as exc:
            HISTORY.append(f"sample failed {exc!r}")
        n += 1
        if n % 2 == 0:
            tail = "\n".join(HISTORY[:4] + HISTORY[4:-60][::8] + ["-- recent --"] + HISTORY[-60:])
            text = f"{head}\n\nworker: {worker()}\n\ndmesg:\n{sh('dmesg -T | tail -40')[-6000:]}\n\n{tail}"[-60000:]
            try:
                api("PATCH", f"check-runs/{run['id']}", {"output": {"title": HISTORY[-1][:120], "summary": NAME, "text": text}})
            except Exception as exc:
                HISTORY.append(f"post failed {exc!r}")
        time.sleep(15)


main()
