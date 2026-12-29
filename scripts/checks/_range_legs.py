"""Per-commit legs for a batched full-tier range (rec-5987, Decision 254).

With FULL_TIER_PREV naming a range of two or more first-parent commits, a check classed per_commit in
docs/contracts/full-tier-range.yaml (range_legs) runs once per commit, with that commit's own check code, against that
commit's parent -- the verdict each merge would get alone. validate.py injects `wrap` through
validation_result.enable_range_legs; the --pre tier never does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from scripts.checks import _common, registry
from scripts.checks.verification import _graduation_git

LEG_TIMEOUT_S = 900
RUN_DEADLINE_S = 40 * 60
LEG_WORKERS = 3
_RUNNER = Path(__file__).with_name("_range_leg_runner.py")
_CONTRACT_REL = "docs/contracts/full-tier-range.yaml"
_UNREACHABLE_ORIGIN = "/nonexistent/range-leg-origin"


class LegSetupError(RuntimeError):
    """A leg tree or its subprocess could not produce a result."""


@dataclass
class _Run:
    pairs: list[tuple[str, str]]
    names: list[str]
    results: dict[str, dict[str, dict[str, Any] | str] | str] = field(default_factory=dict)


_RUN: _Run | None = None


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")


def range_pairs(root: Path) -> list[tuple[str, str]] | None:
    """(parent, commit) per first-parent commit after push_context_base(root), oldest first; None unless two or more."""
    if not os.environ.get(_common.FULL_TIER_PREV_ENV, "").strip():
        return None
    base = _common.push_context_base(root)
    if base is None:
        return None
    listed = _git(["rev-list", "--first-parent", "--reverse", f"{base}..HEAD"], root)
    if listed.returncode != 0:
        raise LegSetupError(f"rev-list failed: {listed.stderr.strip()}")
    commits = listed.stdout.split()
    if len(commits) < 2:
        return None
    pairs: list[tuple[str, str]] = []
    for commit in commits:
        parent = _git(["rev-parse", f"{commit}^"], root)
        if parent.returncode != 0:
            raise LegSetupError(f"{commit[:8]} has no first parent")
        pairs.append((parent.stdout.strip(), commit))
    return pairs


def _read_per_commit(root: Path) -> list[str]:
    block = yaml.safe_load((root / _CONTRACT_REL).read_text(encoding="utf-8"))["range_legs"]
    names = block["per_commit"]
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError("range_legs.per_commit is not a list of strings")
    return names


def _prepare_leg_tree(root: Path, commit: str, dest: Path) -> Path:
    cloned = _git(["clone", "--shared", "--no-checkout", "-q", str(root), str(dest)], root)
    if cloned.returncode != 0:
        raise LegSetupError(f"clone failed: {cloned.stderr.strip()}")
    steps = (
        ["update-ref", "refs/remotes/origin/main", commit],
        ["symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"],
        ["checkout", "-q", "--detach", commit],
        ["remote", "set-url", "origin", _UNREACHABLE_ORIGIN],
    )
    for step in steps:
        done = _git(step, dest)
        if done.returncode != 0:
            raise LegSetupError(f"git {step[0]} failed: {done.stderr.strip()}")
    exclude = dest / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as handle:
        handle.write("\n/.venv\n")
    _graduation_git._provision_venv_symlink(dest, root)
    status = _git(["status", "--porcelain"], dest)
    if status.returncode != 0 or status.stdout.strip():
        raise LegSetupError(f"leg tree is not clean: {status.stdout.strip()[:200] or status.stderr.strip()}")
    return dest


def _teardown(tree: Path) -> None:
    venv = tree / ".venv"
    if venv.is_symlink():
        venv.unlink()
    shutil.rmtree(tree, ignore_errors=True)


def _leg_env(leg: Path, parent: str) -> dict[str, str]:
    env = dict(os.environ)
    src = leg / "packages" / "ontheloop-py" / "src"
    paths = ([str(src)] if src.is_dir() else []) + [str(leg)]
    env.update(
        {
            "OTL_PROJECT_ROOT": str(leg),
            "PYTHONPATH": os.pathsep.join(paths),
            "GITHUB_EVENT_NAME": "push",
            _common.FULL_TIER_PREV_ENV: parent,
            _common.FULL_TIER_LAST_GREEN_ENV: "",
        }
    )
    env.pop("GITHUB_EVENT_BEFORE", None)
    return env


def _validated(raw: object, names: list[str]) -> dict[str, dict[str, Any] | str]:
    import json  # noqa: PLC0415

    data = json.loads(str(raw))
    if not isinstance(data, dict):
        raise LegSetupError("leg JSON is not an object")
    if isinstance(data.get("__setup_error__"), str):
        raise LegSetupError(str(data["__setup_error__"]))
    out: dict[str, dict[str, Any] | str] = {}
    for name in names:
        item = data.get(name)
        decl = item.get("declaration") if isinstance(item, dict) else None
        detail = item.get("failure_detail") if isinstance(item, dict) else None
        failed = item.get("failed") if isinstance(item, dict) else None
        ok = (
            isinstance(item, dict)
            and isinstance(failed, list)
            and all(isinstance(x, str) for x in failed)
            and (decl is None or (isinstance(decl, dict) and decl.get("kind") in ("examined", "skipped")))
            and (detail is None or (isinstance(detail, list) and all(isinstance(x, str) for x in detail)))
        )
        out[name] = item if ok else f"result for {name} is missing or ill-typed"  # type: ignore[assignment]
    return out


def _run_leg(root: Path, parent: str, commit: str, names: list[str], timeout: float) -> dict[str, dict[str, Any] | str]:
    work = Path(tempfile.mkdtemp(prefix="range-leg-"))
    tree: Path | None = None
    try:
        tree = _prepare_leg_tree(root, commit, work / "tree")
        runner = work / _RUNNER.name
        shutil.copyfile(_RUNNER, runner)
        out = work / "out.json"
        cmd = [sys.executable, str(runner), "--out", str(out), "--sha8", commit[:8], *names]
        try:
            done = subprocess.run(
                cmd, cwd=str(tree), env=_leg_env(tree, parent), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired as exc:
            raise LegSetupError(f"leg subprocess timed out after {int(timeout)} s") from exc
        if done.returncode != 0 or not out.is_file():
            raise LegSetupError(f"runner exited {done.returncode}: {(done.stderr or '').strip()[-300:]}")
        return _validated(out.read_text(encoding="utf-8"), names)
    except LegSetupError:
        raise
    except Exception as exc:  # noqa: BLE001 -- any other leg failure is one attributed setup label, never a skip
        raise LegSetupError(f"{type(exc).__name__}: {exc}") from exc
    finally:
        if tree is not None:
            _teardown(tree)
        shutil.rmtree(work, ignore_errors=True)


def _ensure_run(root: Path, pairs: list[tuple[str, str]], names: list[str]) -> _Run:
    global _RUN
    if _RUN is not None:
        return _RUN
    deadline = time.monotonic() + RUN_DEADLINE_S

    def leg(pair: tuple[str, str]) -> dict[str, dict[str, Any] | str] | str:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "leg run deadline of 40 min exceeded"
        try:
            return _run_leg(root, *pair, names, min(LEG_TIMEOUT_S, remaining))
        except LegSetupError as exc:
            return str(exc)

    # A batch reaches about 20 merges, so legs in turn would leave it minutes inside main-validate's 90 (rec-5501).
    with ThreadPoolExecutor(LEG_WORKERS) as pool:
        results = dict(zip([commit for _parent, commit in pairs], pool.map(leg, pairs)))
    _RUN = _Run(pairs, names, results)
    return _RUN


def reset() -> None:
    global _RUN
    _RUN = None


def _compose(name: str, run: _Run, failed: list[str]) -> None:
    examined_total = 0
    unit: str | None = None
    skipped_reasons: list[str] = []
    examining = skipped = 0
    details: list[str] = []
    notes: list[str] = []
    for _parent, commit in run.pairs:
        prefix = f"[range leg {commit[:8]}]"
        leg = run.results.get(commit)
        if isinstance(leg, str):
            failed.append(f"{prefix} setup failed: {leg}")
            continue
        item = leg[name] if leg is not None else "missing"
        if isinstance(item, str):
            failed.append(f"{prefix} setup failed: {item}")
            continue
        failed.extend(f"{prefix} {label}" for label in item["failed"])
        if item["failure_detail"]:
            details.extend(f"{prefix} {d}" for d in item["failure_detail"])
        decl = item["declaration"]
        if isinstance(decl, dict) and decl["kind"] == "examined":
            examining += 1
            examined_total += int(decl.get("count") or 0)
            unit = unit or (decl.get("unit") if isinstance(decl.get("unit"), str) else None)
        elif isinstance(decl, dict):
            skipped += 1
            skipped_reasons.append(str(decl.get("reason")))
            notes.append(f"{commit[:8]} ({decl.get('reason')})")
    if details:
        registry.failure_detail(details)
    if examining:
        registry.examined(examined_total, unit=unit or "items")
        if notes:
            print(f"NOTE: {name} skipped range legs: {'; '.join(notes)}")
    elif skipped and skipped == len(run.pairs):
        registry.skipped("; ".join(dict.fromkeys(skipped_reasons)))


def wrap(name: str, fn: Callable[[list[str]], None]) -> Callable[[list[str]], None]:
    """The dispatch wrapper validation_result.dispatch_recording routes each check through (full tier only)."""
    root = _common.ROOT
    try:
        pairs = range_pairs(root)
    except LegSetupError as exc:
        return _failing(fn, f"[range legs] range unreadable: {exc}")
    if pairs is None:
        return fn
    try:
        names = _read_per_commit(root)
    except Exception as exc:  # noqa: BLE001 -- a malformed or unreadable block fails closed, never defaults to union
        return _failing(fn, f"[range legs] range_legs block unreadable: {type(exc).__name__}: {exc}")
    if name not in names:
        return fn

    def legs(failed: list[str]) -> None:
        _compose(name, _ensure_run(root, pairs, names), failed)

    return legs


def _failing(fn: Callable[[list[str]], None], label: str) -> Callable[[list[str]], None]:
    def run(failed: list[str]) -> None:
        fn(failed)
        failed.append(label)

    return run


wrap.reset = reset  # type: ignore[attr-defined]
