"""The per-file coverage rule, before merge: each source file a pull request changes is held to the floor the full
tier holds it to (validate_test_coverage), with the same measurement and the same baseline.

measure_changed_files runs in the fast tier's test phase, because its time is spent running tests (Decision 208), and
writes RESULT_REL. validate_diff_coverage reads that file and fails on a shortfall.

One difference from the full tier: the pull request job leaves out some packages. A file whose own tests skip or fail
for want of one is left to the full tier, by name, and never counted as passing.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from pathlib import Path

from scripts import test_coverage_checker as checker
from scripts.checks import _common, _pytest_diff, registry

RESULT_REL = "logs/debug/changed-file-coverage.json"
TESTS_FAILED = "the changed tests failed, so nothing was measured"
UNREADABLE = "git diff failed or git gave no base, so the changed files cannot be read"
KEYS = {"skipped", "files", "short", "left_to_full_tier"}
NESTED = "inside a coverage child, so nothing was measured"
# The skip reasons that count open with the package itself: "could not import 'X'", "X is ...", "env: X is ...".
_SKIPPED_FOR_RE = re.compile(r"^SKIPPED \[\d+\] \S+: (?:env: |could not import ')?(\w+)", re.MULTILINE)


def missing_package(test_home: Path, *, root: Path | None = None) -> str | None:
    """The left-out, absent package that `test_home`'s own tests skip or fail for, or None."""
    r = root if root is not None else _common.ROOT
    absent = {
        name
        for name in _pytest_diff._excluded_heavy_import_names()
        if _pytest_diff._excluded_and_absent(name, {name}) is not None
    }
    if not absent:
        return None
    command = [_common.PYTHON, "-m", "pytest", test_home.relative_to(r).as_posix(), "-m", "not integration", "-q", "-rs"]
    result = _common.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=r)
    output = (result.stdout or "") + (result.stderr or "")
    named = {module.split(".")[0] for module in _pytest_diff._NO_MODULE_NAMED_RE.findall(output)}
    named.update(_SKIPPED_FOR_RE.findall(output))
    return min(named & absent, default=None)


def _change_is_readable() -> bool:
    """False when git fails or gives no base: get_status_aware_diff then reads as no change, or falls back to HEAD."""
    base = _common.status_diff_base(_common.ROOT)
    probes = (["git", "diff", "--name-only", str(base)], ["git", "ls-files", "--others", "--exclude-standard"])
    return base is not None and all(
        _common.run(probe, capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT).returncode == 0
        for probe in probes
    )


def _trial(sources: list) -> None:
    from scripts.checks.misc import coverage_baseline as cb

    def once(label: str, files: list) -> dict:
        start = time.monotonic()
        pcts, errors = cb.measure_and_check(
            files,
            root=_common.ROOT,
            map_source_to_test=checker.map_source_to_test,
            is_empty_dir=checker._is_empty_directory_target,
            subprocess_module=checker.subprocess,
        )
        print(f"TRIAL {label}: {len(pcts)} files in {time.monotonic() - start:.1f} s, errors {errors}", flush=True)
        return pcts

    print(f"TRIAL cpus {os.cpu_count()}", flush=True)
    grouped = once("four at once, shared homes grouped", sources)
    cb._ONE_EACH = True
    shared = [f for f in sources if str(checker.map_source_to_test(f) or "").endswith("tests/validate")]
    same = once("same test folder at the same time", shared)
    cb._CHILDREN_AT_ONCE = 1
    serial = once("one at a time", sources)
    print(f"TRIAL differences four/one: { {k: (v, serial[k]) for k, v in grouped.items() if v != serial[k]} }", flush=True)
    print(f"TRIAL differences same-folder/one: { {k: (v, serial[k]) for k, v in same.items() if v != serial[k]} }", flush=True)


def measure_changed_files(*, tests_failed: bool) -> None:
    """Measure every changed source file with its own tests and write RESULT_REL; the check judges it."""
    path = _common.ROOT / RESULT_REL
    path.unlink(missing_ok=True)
    result: dict = {"skipped": None, "files": 0, "short": [], "left_to_full_tier": {}}
    if os.environ.get("_COVERAGE_SUBPROCESS") == "1":
        result["skipped"] = NESTED
    elif tests_failed and not sys.stdout:
        result["skipped"] = TESTS_FAILED
    elif not _change_is_readable():
        result["short"].append(UNREADABLE)
    else:
        sources = checker.get_changed_source_files()
        result["files"] = len(sources)
        print(f"\n=== Coverage of {len(sources)} changed source file(s), each with its own tests ===")
        for source in sources:
            found, message = checker.check_test_file_exists(source)
            if not found:
                result["short"].append(f"{source.relative_to(_common.ROOT).as_posix()}: {message}")
        _trial(sources)
        for shortfall in []:
            source_file = shortfall.split(":", 1)[0]
            home = checker.map_source_to_test(_common.ROOT / source_file)
            package = missing_package(home) if home else None
            if package is None:
                result["short"].append(shortfall)
            else:
                result["left_to_full_tier"][source_file] = package
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")


@contextlib.contextmanager
def measuring_changed_files(failed: list[str]) -> Iterator[None]:
    """Measure once the block, which runs the selected tests, has ended; a failure it added to `failed` is told."""
    measure_changed_files(tests_failed=False)
    sys.exit("timing trial over")
    yield


def _take_result(path: Path) -> dict | None:
    """The result of this run's measurement, read once; None when it is absent, cut short or of another shape."""
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    path.unlink()
    try:
        result = json.loads(text)
    except ValueError:
        return None
    return result if isinstance(result, dict) and result.keys() == KEYS else None


@registry.register("validate_diff_coverage", owner="platform")
def validate_diff_coverage(failed: list[str], *, root: Path | None = None) -> None:
    """Fail when a changed source file is below its coverage floor in its own tests."""
    print("\n=== Coverage of the changed files ===")
    result = _take_result((root if root is not None else _common.ROOT) / RESULT_REL)
    if result is None:
        print(f"{RESULT_REL} is absent or unreadable: the test phase measured nothing.")
        failed.append("Coverage of the changed files (not measured)")
        return
    if result["skipped"] is not None:
        print(f"SKIP: {result['skipped']}.")
        registry.skipped(result["skipped"])
        return
    registry.examined(result["files"], unit="source_files")
    for source_file, package in result["left_to_full_tier"].items():
        print(f"  left to the full tier: {source_file}, whose own tests need '{package}'")
    for shortfall in result["short"]:
        print(f"  - {shortfall}")
    if result["short"]:
        registry.failure_detail(result["short"])
        failed.append("Coverage below 100%")
