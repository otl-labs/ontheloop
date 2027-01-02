"""The pull request half of the mypy error-count ratchet: a new type error stops the change that adds it.

Reads the source files a change adds or edits and the source files that import one of them, directly or through a
package __init__ that passes its names on. An error that the base already holds never fails a change: main's colour is not
the change's. validate_mypy_ratchet reads the whole tree after the merge.
"""

from __future__ import annotations

import contextvars
import io
import re
import subprocess
import tarfile
import tempfile
import threading
import tomllib
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

from scripts.checks import _common, registry
from scripts.checks._source_roots import SourceRoot, declared_source_roots, module_stem, path_to_module, prefixes
from scripts.checks._testpaths import PYPROJECT_REL
from scripts.checks.typing import mypy_baseline
from scripts.paths import role_rel

_LABEL = "mypy errors in changed files"
_ERROR_RE = re.compile(r"^(?P<path>[^:]+):\d+(?::\d+)*: error: ")
_NOT_FOUND_RE = re.compile(r'module named "(?P<head>[^".]+)[^"]*"\s+\[import-not-found\]$')
_PIN_RE = re.compile(r"^(?:mypy|types-)[^\s=]*==\S+", re.MULTILINE)
_STOPPED_EARLY = "errors prevented further checking"

_Run = tuple[list[str], str | None]
_Key = tuple[Path, list[str] | None]
_early: tuple[_Key, Future[_Run]] | None = None


@dataclass(frozen=True)
class _Scope:
    """What one read covers. `targets` is None for the whole tree and empty when no source file changed."""

    roots: tuple[SourceRoot, ...]
    base: str | None
    targets: list[str] | None


def _checker_settings(pins: str, pyproject: str) -> tuple[list[str], object]:
    try:
        tool = tomllib.loads(pyproject).get("tool", {})
    except tomllib.TOMLDecodeError:
        return _PIN_RE.findall(pins), pyproject
    return _PIN_RE.findall(pins), tool.get("mypy")


def _checker_changed(changed: set[str], base: str) -> bool:
    """True when the change moves the mypy or stub pins or mypy's settings, or when the base copy cannot be read."""
    paths = (role_rel("requirements_dev"), PYPROJECT_REL)
    if not changed.intersection(paths):
        return False
    before = []
    for rel in paths:
        shown = _common.run(
            ["git", "show", f"{base}:{rel}"], capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT
        )
        if shown.returncode != 0:
            return True
        before.append(shown.stdout)
    after = [(_common.ROOT / rel).read_text(encoding="utf-8") if (_common.ROOT / rel).is_file() else "" for rel in paths]
    return _checker_settings(before[0], before[1]) != _checker_settings(after[0], after[1])


def _quoted_names() -> set[str]:
    """Changed and untracked names read with -z: without it git quotes a non-ASCII name and the shared diff drops it."""
    base = _common.status_diff_base() or "HEAD"
    names: set[str] = set()
    for command in (
        ["git", "diff", "--name-only", "--diff-filter=d", "-z", base],
        ["git", "ls-files", "-z", "-o", "--exclude-standard"],
    ):
        listed = _common.run(command, capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT)
        names.update(name for name in listed.stdout.split("\0") if name)
    return names


def _path_of(module: str, roots: tuple[SourceRoot, ...]) -> str | None:
    stem = module_stem(module, roots)
    return next((rel for rel in (f"{stem}.py", f"{stem}/__init__.py") if (_common.ROOT / rel).is_file()), None)


def _with_importers(changed: list[str], roots: tuple[SourceRoot, ...]) -> list[str]:
    from scripts.dependency_graph import build_graph, import_subgraph  # noqa: PLC0415 -- networkx loads on use

    graph = import_subgraph(build_graph(repo_root=_common.ROOT))
    found = set(changed)
    waiting = [m for m in (path_to_module(rel, roots) for rel in changed) if m]
    while waiting:
        module = waiting.pop()
        for importer in graph.predecessors(module) if module in graph else ():
            rel = _path_of(importer, roots)
            if rel is None or rel in found or not rel.startswith(prefixes(roots)):
                continue
            found.add(rel)
            if rel.endswith("/__init__.py"):
                waiting.append(importer)
    return sorted(found)


def _errors_by_file(stdout: str, roots: tuple[SourceRoot, ...]) -> dict[str, list[str]]:
    """Error lines per source file. A missing third-party package is the environment's, not the change's, so it is left out."""
    own = {root.name for root in roots}
    errors: dict[str, list[str]] = {}
    for line in stdout.splitlines():
        match = _ERROR_RE.match(line)
        path = match["path"].removeprefix(f"{_common.ROOT}/") if match else ""
        if not path.startswith(prefixes(roots)):
            continue
        missing = _NOT_FOUND_RE.search(line)
        if missing and missing["head"] not in own:
            continue
        errors.setdefault(path, []).append(line)
    return errors


def _base_counts(paths: list[str], base: str, roots: tuple[SourceRoot, ...]) -> dict[str, int]:
    """Each path's error count at the base, read in a throwaway copy of its source. Empty when the base cannot be read."""
    wanted = [PYPROJECT_REL, *(root.directory for root in roots)]
    packed = _common.run(["git", "archive", "--format=tar", base, *wanted], cwd=_common.ROOT, stdout=subprocess.PIPE)
    if packed.returncode != 0:
        return {}
    with tempfile.TemporaryDirectory() as folder:
        tree = Path(folder)
        with tarfile.open(fileobj=io.BytesIO(packed.stdout)) as archive:
            archive.extractall(tree, filter="data")
        there = [path for path in paths if (tree / path).is_file()]
        stdout = mypy_baseline.mypy_stdout([], there, tree) if there else None
    return {path: len(lines) for path, lines in _errors_by_file(stdout or "", roots).items()}


def _scope(failed: list[str]) -> _Scope | None:
    """The files the check reads, or None after appending why they cannot be worked out."""
    declared = declared_source_roots(_common.ROOT)
    if declared.state != "declared":
        failed.append(f"{_LABEL}: {declared.reason}")
        return None
    base = _common.status_diff_base()
    # get_status_aware_diff drops a failed git diff in silence, which would read as "nothing changed".
    probe = _common.run(["git", "diff", "--name-status", base or "HEAD"], capture_output=True, cwd=_common.ROOT)
    if probe.returncode != 0:
        failed.append(f"{_LABEL}: git diff failed, so the change cannot be read")
        return None
    present = {path for status, path in _common.get_status_aware_diff() if status != "D"} | _quoted_names()
    if base is None or _checker_changed(present, base):
        return _Scope(declared.roots, base, None)
    changed = sorted(p for p in present if p.endswith(".py") and p.startswith(prefixes(declared.roots)))
    return _Scope(declared.roots, base, _with_importers(changed, declared.roots) if changed else [])


def start_early() -> None:
    """Start the check's mypy run before its turn, so that it can use a processor the other checks leave idle."""
    global _early
    _early = None
    try:
        scope = _scope([])
    except Exception:  # noqa: BLE001 -- the check meets the same error at its turn and reports it there
        return
    if scope is None or scope.targets == []:
        return
    targets = scope.targets
    run: Future[_Run] = Future()

    def read() -> None:
        failed: list[str] = []
        try:
            run.set_result((failed, mypy_baseline.mypy_stdout(failed, targets)))
        except BaseException as exc:  # noqa: BLE001 -- handed to the check, which raises it
            run.set_exception(exc)

    # A new thread does not inherit the caller's context, and use_project selects the project root there.
    threading.Thread(target=contextvars.copy_context().run, args=(read,), daemon=True).start()
    _early = ((_common.ROOT, targets), run)


@registry.register("validate_mypy_changed", owner="platform")
def validate_mypy_changed(failed: list[str]) -> None:
    """Fails a change whose source files, or the files that use them, hold more type errors than the baseline and the base."""
    print(f"\n=== {_LABEL} ===")
    print("Blocking. The informational mypy section also lists test files, which do not count here.")
    global _early
    early, _early = _early, None
    scope = _scope(failed)
    if scope is None or scope.targets == []:
        if scope is not None:
            print("No source file changed.")
        registry.examined(0, unit="python_files")
        return
    roots, base, targets = scope.roots, scope.base, scope.targets
    print(f"Reading {'the whole tree' if targets is None else f'{len(targets)} file(s)'}.")
    if early is not None and early[0] == (_common.ROOT, targets):
        errors_of_run, stdout = early[1].result()
        failed.extend(errors_of_run)
    else:
        stdout = mypy_baseline.mypy_stdout(failed, targets)
    if stdout is None:
        registry.examined(0, unit="python_files")
        return
    errors = _errors_by_file(stdout, roots)
    allowed = mypy_baseline.load_baseline()
    registry.examined(len(targets) if targets is not None else len(set(errors) | set(allowed)), unit="python_files")
    over = [p for p, lines in sorted(errors.items()) if len(lines) > allowed.get(p, mypy_baseline.DEFAULT_ERROR_COUNT)]
    if over and base is not None and targets is not None:
        inherited = _base_counts(over, base, roots)
        for path in [p for p in over if len(errors[p]) <= inherited.get(p, 0)]:
            print(f"{path}: {len(errors[path])} type error(s), all of them already on the base; not this change's.")
            over.remove(path)
    for path in over:
        print(f"{path}: {len(errors[path])} type error(s), {allowed.get(path, mypy_baseline.DEFAULT_ERROR_COUNT)} allowed:")
        print("\n".join(f"  {line}" for line in errors[path]))
    if over:
        failed.append(_LABEL)
        registry.failure_detail(over)
    elif _STOPPED_EARLY in stdout:
        print(stdout)
        failed.append(f"{_LABEL}: mypy stopped before it had read every file")
    else:
        print("No new type errors.")
