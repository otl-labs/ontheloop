"""Coverage baseline: one-time grandfather roster + measurement engine (Decision 130 style,
tamper guard mirrors Decision 128's validate_sloc_budget_raises).

Collocates the baseline's semantics (load/compare) with its enforcement
(`validate_coverage_baseline_edits`) in one file (AGENTS.md collocation rule), and hosts the
per-file pytest+coverage measurement mechanics that used to live in
scripts/test_coverage_checker.py (moved here under the Decision 102/128 decompose-by-default
SLOC rule -- that file re-exports `measure_per_file_coverage` as a one-line facade).

`measure_and_check`/`measure_per_file_coverage` deliberately access `map_source_to_test`,
`_is_empty_directory_target`, `ROOT`, and `subprocess` via the scripts.test_coverage_checker
MODULE OBJECT (an attribute lookup at call time), not a direct name import -- this is what lets
existing `unittest.mock.patch("test_coverage_checker.<name>")` call sites keep intercepting
correctly after the relocation (the patch mutates the attribute on that module object, and an
attribute lookup on the same object sees the patched value; a `from ... import name` binding
would not).

A changed file WITHOUT an ontheloop/checks/coverage_baseline.yaml entry keeps DEFAULT_COVERAGE_PCT
(Decision 48 V2 row, narrowed by forward reference in the carrying Decision); a file WITH an
entry passes iff measured >= that entry's threshold. Lowering an entry, or registering a new
sub-100 entry, requires an inline `# baseline-lowered: dec-NNN <reason>` marker naming a real
`## Decision NNN:` header whose body actually authorizes the entry (Decision 165 marker-guard
consolidation upgraded this from existence to authorization) -- raises and removals are always
unrestricted. When ontheloop/checks/coverage_baseline.yaml does not exist at origin/main (e.g. the
seeding PR itself), the guard SKIPs rather than treating "missing base" as "empty base"
(mirrors scripts.checks._marker_guard.default_base_reader's contract).

The tamper-guard half (`validate_coverage_baseline_edits`) delegates its diff/authorization
mechanics to scripts.checks._marker_guard (shared across all five raise-marker guards); this
module owns only the registry's own RegistrySpec binding plus the measurement engine below.

The coverage child runs in its own session (``start_new_session=True``) so a timeout or an
interrupt while waiting kills its whole process group through ``_process_group.kill_and_reap``
without ever signalling this process's group. Accepted residuals: (a) a SIGTERM/SIGKILL delivered
to validate itself raises no Python exception, so a still-running detached coverage child is
orphaned and may later write .coverage.json or .coverage into the repo root (before this change a
group-directed kill took it down with validate; moving those artefacts out of the root is owned by
rec-3615/rec-3282); (b) the timeout arm is POSIX-only, matching the vp-replay "every surface is
Linux" precedent.

The child selects tests with `-m "not integration"`, the same expression the full-tier unit-test command uses, so a
live-boundary test never runs inside a coverage measurement (rec-4273).

Every per-file coverage child runs on coverage.py's sysmon core (rec-4365): PEP 669 monitoring
disables line events for untraced code, where the C tracer still pays a per-event callback.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import yaml

from scripts.checks import _common, _marker_guard, _process_group, registry
from scripts.paths import role_rel

DEFAULT_COVERAGE_PCT = 100.0

# Not raised to fit a slow target: rec-4370 owns runtime drift from causes other than the YAML
# parse cost rec-4365 fixed, and a timeout is a recorded failure.
COVERAGE_TIMEOUT_SECONDS = 300

# PEP 669 monitoring core (rec-4365): disables per-line callbacks for untraced code, where the
# default C tracer still pays one per event. pyproject.toml's [tool.coverage.run] sets the same
# core for every other --cov run; the variable below keeps the child on it under any --cov-config
# or root. coverage.py falls back to its default core with a warning, never an error, if sysmon
# is unusable.
COVERAGE_CORE = "sysmon"

# A hosted runner has four cores, and one child is one busy process.
_CHILDREN_AT_ONCE = 4
_ONE_EACH = False


def load_baseline(path=None) -> dict[str, float]:
    """Load {repo-relative path: baseline pct} from ontheloop/checks/coverage_baseline.yaml."""
    p = path or (_common.ROOT / role_rel("coverage_baseline"))
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    entries = data.get("entries") or {}
    return {str(k): round(float(v), 1) for k, v in entries.items()}


def compare(measured_pct: float, rel_path: str, baseline: dict[str, float] | None = None) -> bool:
    """True (pass) iff measured_pct >= the file's baseline threshold (DEFAULT_COVERAGE_PCT if unbaselined)."""
    table = baseline if baseline is not None else load_baseline()
    threshold = table.get(rel_path, DEFAULT_COVERAGE_PCT)
    return round(measured_pct, 1) >= threshold


@dataclass
class _Run:
    """One test home's measuring run: the source files it stands for, and what came back."""

    test_rel: str
    sources: list[tuple[str, str, str]] = field(default_factory=list)  # (result key, repo-relative path, --cov target)
    output: str = ""
    returncode: int | None = None
    timed_out: bool = False
    report: str | None = None


def _run_child(run: _Run, folder: Path, *, root, subprocess_module, live: set) -> None:
    """Run one home's tests in a detached child whose data file and report live in `folder`, and fill `run`."""
    report = folder / "report.json"
    child_env = os.environ.copy()
    child_env["_COVERAGE_SUBPROCESS"] = "1"
    child_env["COVERAGE_CORE"] = COVERAGE_CORE
    child_env["COVERAGE_FILE"] = str(folder / "data")
    targets = list(dict.fromkeys(target for _, _, target in run.sources))
    with subprocess_module.Popen(
        [
            sys.executable,
            "-m",
            "pytest",
            run.test_rel,
            "-m",
            "not integration",
            *(f"--cov={target}" for target in targets),
            f"--cov-report=json:{report}",
            "-q",
            "--no-header",
        ],
        stdout=subprocess_module.PIPE,
        stderr=subprocess_module.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=root,
        env=child_env,
        start_new_session=True,
    ) as proc:
        live.add(proc)
        began = time.monotonic()
        try:
            stdout, stderr = proc.communicate(timeout=COVERAGE_TIMEOUT_SECONDS)
        except subprocess_module.TimeoutExpired:
            stdout, stderr = _process_group.kill_and_reap(proc)
            run.timed_out = True
        except BaseException:
            _process_group.kill_and_reap(proc)
            raise
        finally:
            live.discard(proc)
        run.output = stdout + stderr
        print(f"TRIAL child {run.test_rel}: {time.monotonic() - began:.1f} s", flush=True)
        run.returncode = proc.returncode
    if report.exists():
        run.report = report.read_text(encoding="utf-8", errors="replace")


def _run_children(runs: list[_Run], *, root, subprocess_module) -> None:
    """Run every child, at most _CHILDREN_AT_ONCE at a time. An interrupt kills each one still running, then is raised."""
    live: set = set()
    with tempfile.TemporaryDirectory(prefix="ontheloop-coverage-", ignore_cleanup_errors=True) as temp:
        folders = [Path(temp) / str(n) for n in range(len(runs))]
        for folder in folders:
            folder.mkdir()
        with ThreadPoolExecutor(max_workers=min(_CHILDREN_AT_ONCE, os.cpu_count() or 1)) as pool:
            futures = [
                pool.submit(_run_child, run, folder, root=root, subprocess_module=subprocess_module, live=live)
                for run, folder in zip(runs, folders)
            ]
            try:
                for future in futures:
                    future.result()
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                while any(not future.done() for future in futures):
                    for proc in list(live):
                        _process_group.kill_group(proc)
                    wait(futures, timeout=0.1)
                raise


def _judge(run: _Run, rel_str: str, baseline_table: dict[str, float], errors: list) -> float | None:
    """One source file's percentage from its home's run, or None with the reason added to `errors`."""
    if run.timed_out:
        print(
            f"  [diagnostic] {rel_str}: coverage subprocess killed at {COVERAGE_TIMEOUT_SECONDS}s; "
            f"output tail={run.output[-500:]!r}"
        )
        errors.append(f"{rel_str}: coverage check timed out ({COVERAGE_TIMEOUT_SECONDS}s)")
        return None
    if run.report is None:
        errors.append(f"{rel_str}: the coverage run left no report (pytest exit {run.returncode})")
        return None
    try:
        data = json.loads(run.report)
    except json.JSONDecodeError:
        errors.append(f"{rel_str}: the coverage run left an unreadable report (pytest exit {run.returncode})")
        return None
    matched: dict[str, float] = {}
    missing_by_key: dict[str, list] = {}
    for file_key, file_data in data.get("files", {}).items():
        normalised_key = file_key.replace("\\", "/")
        if rel_str in normalised_key or normalised_key.endswith(rel_str):
            matched[file_key] = file_data.get("summary", {}).get("percent_covered", 0.0)
            missing_by_key[file_key] = file_data.get("missing_lines", [])
    if not matched:
        errors.append(f"{rel_str}: 0% coverage (no tests exercise this file)")
        return None
    worst_key, pct = min(matched.items(), key=lambda kv: kv[1])

    # "sub-threshold" is decided by the load_baseline/compare pair, never by "has missing lines": the baseline file
    # carries live sub-100 entries that legitimately PASS. Printed, never appended to `errors`: check_per_file_coverage
    # appends its own baseline-aware message to that list.
    if not compare(pct, rel_str, baseline_table):
        print(
            f"  [diagnostic] {rel_str}: {pct:.1f}% line coverage below threshold -- missing lines "
            f"{missing_by_key[worst_key]}; coverage subprocess exit {run.returncode}; output tail={run.output[-500:]!r}"
        )
    return pct


def measure_and_check(source_files: list, *, root, map_source_to_test, is_empty_dir, subprocess_module) -> tuple:
    """Run pytest coverage for each source file, with that file's own tests.

    Returns ({str(resolved path): measured pct | None}, hard-error strings unrelated to the
    baseline compare -- coverage timeouts and "no tests exercise this file"). A None value
    means no usable measurement was produced.

    Files with the same test home share one run, because the tests, and so the lines they reach, are the same. Runs go
    at most _CHILDREN_AT_ONCE at a time, each with a data file and a report of its own; results, errors and printed
    lines keep the order of `source_files`.

    `root`/`map_source_to_test`/`is_empty_dir`/`subprocess_module` are passed in by the caller
    (scripts/test_coverage_checker.py) rather than imported here, so the lookup happens on the
    CALLER's own module globals -- this is what keeps `patch("test_coverage_checker.<name>")`
    (which patches an attribute on whichever module object loaded that file) intercepting
    correctly, including the ad hoc `importlib.spec_from_file_location` copy the legacy split
    test suite (tests/fixtures/coverage_checker_module.py) loads under a bare module name.
    """
    runs: dict[str, _Run] = {}
    order: list[tuple[str, str, _Run]] = []
    for source_path in source_files:
        try:
            rel = source_path.resolve().relative_to(root)
        except ValueError:
            continue
        test_path = map_source_to_test(source_path)
        if test_path is None or not test_path.exists() or is_empty_dir(test_path):
            continue
        key = str(source_path.resolve())
        rel_str = str(rel).replace("\\", "/")
        # rec-943: --cov must be the file's PARENT DIRECTORY, never a single .py path --
        # coverage.py treats a --cov/source entry as an importable name or a directory; a
        # single-file dotted/path spec silently collects no data at all (module-not-imported +
        # no-data-collected), which would otherwise masquerade as a pass.
        cov_target = str(rel.parent)
        test_rel = str(test_path.relative_to(root)).replace("\\", "/")
        print(f"  mapping: {rel} -> {test_rel} (--cov={cov_target})")
        run = runs.setdefault(f"{key}{test_rel}" if _ONE_EACH else test_rel, _Run(test_rel))
        run.sources.append((key, rel_str, cov_target))
        order.append((key, rel_str, run))

    _run_children(list(runs.values()), root=root, subprocess_module=subprocess_module)

    errors: list = []
    baseline_table = load_baseline(root / role_rel("coverage_baseline"))
    pcts = {key: _judge(run, rel_str, baseline_table, errors) for key, rel_str, run in order}
    return pcts, errors


_SPEC = _marker_guard.RegistrySpec(
    role="coverage_baseline",
    token="baseline-lowered",
    gated_direction="down",
    extractor=_marker_guard.make_flat_extractor("baseline-lowered", value_type=float),
    gates_new_entry=lambda value: value < DEFAULT_COVERAGE_PCT,
    label="Coverage baseline tamper guard",
)


@registry.register("validate_coverage_baseline_edits", owner="platform")
def validate_coverage_baseline_edits(
    failed: list[str],
    base_reader: Optional[Callable[[str], Optional[str]]] = None,
) -> None:
    """Fail on an unauthorized ontheloop/checks/coverage_baseline.yaml lowering, new sub-100 entry, or a
    currently-committed marker that no longer authorizes its entry."""
    print(f"\n=== {_SPEC.label} ===")
    violations = _marker_guard.check_diff(_SPEC, base_reader=base_reader) + _marker_guard.check_present_markers(_SPEC)

    if violations:
        print("Coverage baseline tamper-guard violations:")
        for v in violations:
            print(f"  - {v}")
        failed.append(_SPEC.label)
    else:
        print("No unauthorized coverage baseline lowering or new sub-100 registration.")

    current_path = _common.ROOT / _marker_guard.registry_rel(_SPEC)
    entries_examined = len(_SPEC.extractor(current_path.read_text(encoding="utf-8"))) if current_path.exists() else 0
    registry.examined(entries_examined, unit="baseline_entries")
