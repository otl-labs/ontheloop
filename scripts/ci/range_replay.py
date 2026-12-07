"""Replay batched full-tier windows the way main-validate runs them (rec-5987; rec-5501's build reuses this CLI).

Each window is (prev, head). Legs mode (default): per_commit checks run through per-commit legs (each commit's own check
code against its parent), union checks run once in a leg tree of the head with FULL_TIER_PREV=prev. --union runs every
classified check in that one head subprocess (legs off). One TIMING line per window
('TIMING <prev8>..<head8> legs=<s> union=<s>'), then one line per failure label:
'<KIND> <prev8>..<head8> <check> <label>'. KIND is RESIDUAL (dependencies_newer_than_commit) when the lock files differ
between the judged commit and the current checkout (the environment the replay runs in), else RED. Exit 0 only when no
RED line was printed.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _range_legs

_CONTRACT_REL = "docs/contracts/full-tier-range.yaml"
_LOCK_FILES = ("uv.lock", "pyproject.toml", "requirements.txt")


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise ValueError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def _resolve(root: Path, rev: str) -> str:
    return _git(root, "rev-parse", "--verify", f"{rev}^{{commit}}")


def parse_windows(root: Path, windows: list[str], newest: list[int], windows_file: str | None) -> list[tuple[str, str]]:
    """(prev, head) pairs from --window P..H, --newest N and --windows-file ('head prev' per line)."""
    out: list[tuple[str, str]] = []
    for spec in windows:
        prev, sep, head = spec.partition("..")
        if not sep or not prev or not head:
            raise ValueError(f"--window wants P..H, got {spec!r}")
        out.append((_resolve(root, prev), _resolve(root, head)))
    for count in newest:
        head = _resolve(root, "HEAD")
        out.append((_resolve(root, f"HEAD~{count}"), head))
    if windows_file:
        for raw in Path(windows_file).read_text(encoding="utf-8").splitlines():
            parts = raw.split()
            if not parts or raw.lstrip().startswith("#"):
                continue
            if len(parts) != 2:
                raise ValueError(f"windows file line wants 'head prev', got {raw!r}")
            out.append((_resolve(root, parts[1]), _resolve(root, parts[0])))
    return out


def _lock_skew(root: Path, commit: str) -> bool:
    tracked = [f for f in _LOCK_FILES if (root / f).is_file()]
    if not tracked:
        return False
    done = subprocess.run(["git", "diff", "--quiet", commit, "--", *tracked], cwd=str(root), capture_output=True)
    return done.returncode != 0


def _names(root: Path) -> tuple[list[str], list[str]]:
    block = yaml.safe_load((root / _CONTRACT_REL).read_text(encoding="utf-8"))["range_legs"]
    return list(block["per_commit"]), list(block["union"])


def _labels(result: dict[str, dict[str, Any] | str] | str, prefix: str = "") -> list[tuple[str, str]]:
    """(check, label) for every failure of one leg's result."""
    if isinstance(result, str):
        return [("*", f"{prefix}setup failed: {result}")]
    out: list[tuple[str, str]] = []
    for check, item in result.items():
        if isinstance(item, str):
            out.append((check, f"{prefix}setup failed: {item}"))
        else:
            out.extend((check, f"{prefix}{label}") for label in item["failed"])
    return out


UNION_TIMEOUT_S = 3600.0


def _run(
    root: Path, parent: str, commit: str, names: list[str], timeout: float | None = None
) -> dict[str, dict[str, Any] | str] | str:
    try:
        return _range_legs._run_leg(root, parent, commit, names, _range_legs.LEG_TIMEOUT_S if timeout is None else timeout)
    except _range_legs.LegSetupError as exc:
        return str(exc)


def replay_window(root: Path, prev: str, head: str, *, union: bool) -> list[str]:
    per_commit, union_names = _names(root)
    tag = f"{prev[:8]}..{head[:8]}"
    found: list[tuple[str, str, str]] = []
    legs_s = union_s = 0.0
    if union:
        started = time.monotonic()
        found += [(c, lbl, head) for c, lbl in _labels(_run(root, prev, head, per_commit + union_names, UNION_TIMEOUT_S))]
        union_s = time.monotonic() - started
    else:
        started = time.monotonic()
        found += [(c, lbl, head) for c, lbl in _labels(_run(root, prev, head, union_names, UNION_TIMEOUT_S))]
        union_s = time.monotonic() - started
        started = time.monotonic()
        commits = _git(root, "rev-list", "--first-parent", "--reverse", f"{prev}..{head}").split()
        for commit in commits:
            parent = _git(root, "rev-parse", f"{commit}^")
            labels = _labels(_run(root, parent, commit, per_commit), f"[range leg {commit[:8]}] ")
            found += [(c, lbl, commit) for c, lbl in labels]
        legs_s = time.monotonic() - started
    lines = [f"TIMING {tag} legs={legs_s:.0f} union={union_s:.0f}"]
    for check, label, judged in found:
        kind = "RESIDUAL" if _lock_skew(root, judged) else "RED"
        lines.append(f"{kind} {tag} {check} {label}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="scripts.ci.range_replay")
    parser.add_argument("--window", action="append", default=[], help="P..H (any git revisions); repeatable")
    parser.add_argument(
        "--newest", action="append", type=int, default=[], help="the newest N first-parent merges ending at HEAD"
    )
    parser.add_argument("--windows-file", help="one 'head prev' per line")
    parser.add_argument("--union", action="store_true", help="run every classified check in one head subprocess (legs off)")
    args = parser.parse_args(argv)
    root = Path.cwd()
    try:
        windows = parse_windows(root, args.window, args.newest, args.windows_file)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not windows:
        print("ERROR: no window given", file=sys.stderr)
        return 2
    red = 0
    for prev, head in windows:
        for line in replay_window(root, prev, head, union=args.union):
            print(line, flush=True)
            red += line.startswith("RED ")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
