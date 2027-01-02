# complexity-waiver: decision-43
#!/usr/bin/env python3
"""Local CI validation script. Run before every commit.

Runs validation checks that mirror the GitHub Actions CI pipeline.
Default (no flags) runs the full check suite. Use --pre for fast lint/format
checks only during implementation.

Thin CLI (Decision 104, dispatch rewired to per-domain manifests by Decision 169): every check
lives in scripts/checks/<domain>/ and is tagged in the scripts/checks/registry.py check registry,
dispatched via registry.resolve(name) -- never a facade re-export in this file. This file retains
only the argparse surface, the recursion/branch guards, the call sites of the non-check steps, and
re-exports of the shared _common/_scaffolding primitives (back-compat for `patch("validate.<primitive>")`
and `from scripts.validate import <primitive>`). The step bodies live in _scaffolding.py and
_budget_assertion.py; the steps and modes only this repository has are in _repository_steps.py, loaded by name.
"""

import argparse
import fnmatch
import functools
import importlib.util
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path as _Path
from types import ModuleType
from typing import TYPE_CHECKING

# Some callers invoke this file as a direct script path (`python scripts/validate.py`,
# e.g. a hook or CI step) rather than as a
# module (`python -m scripts.validate`); the former does not put the repo root on
# sys.path, so `scripts` would not be importable as a top-level package. Ensure it is,
# before importing scripts.checks.* below.
_REPO_ROOT = _Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Ahead of the imports below: once scripts.checks moves into the package, they are what fails without it.
if __name__ == "__main__":
    from scripts.checks.deps.package_install import require_package

    require_package()

from scripts.checks import _common, registry, validation_result  # noqa: E402

# Facade re-exports: shared primitives (back-compat for `from scripts.validate import ROOT` etc. -- ROOT is a lazy
# attribute below)
# and for `patch("validate.ROOT"/"validate.run"/"validate.PYTHON"/"validate.invoke_step"/
# "validate.get_changed_files")`). Scaffolding below uses the qualified _common.* form so that
# scripts.checks._common is the single interception point for every caller, extracted or not.
from scripts.checks._budget_assertion import BudgetRun, assert_budget  # noqa: E402
from scripts.checks._common import PYTHON, get_changed_files, get_status_aware_diff, invoke_step, run  # noqa: F401,E402
from scripts.checks._scaffolding import (  # noqa: F401,E402
    _build_unit_test_cmd,
    run_coverage_check,
    run_dependency_checks,
    run_lint_checks,
    run_precommit_checks,
    run_pytest_diff,
)
from scripts.checks._source_roots import import_env, require_source_roots  # noqa: E402
from scripts.checks._suite_temp import suite_temp_root  # noqa: E402

_REPOSITORY_STEPS = "scripts.checks._repository_steps"

ROOT: _Path

if not TYPE_CHECKING:
    __getattr__ = _common.root_alias(__name__)


def _dispatch_check(name: str, failed: list[str]) -> None:
    """Resolve a registered check by name via registry.resolve() and call it.

    registry.resolve(name) imports the check's DEFINING module and does a late-bound getattr at
    call time (Decision 169, amending Decision 104's namespace-dict dispatch) -- so
    `patch("<the check's defining module>.<name>", ...)` continues to intercept, and the resolved
    callable is never cached across dispatches.
    """
    validation_result.dispatch_recording(name, failed, registry.resolve(name))


def _pre_glob_match(path: str, glob: str) -> bool:
    """fnmatch-based match of a single repo-relative path against a single pre_globs pattern.

    fnmatch's `*` already crosses path separators (unlike pathlib/glob.glob's non-recursive
    `*`), so a `**` segment (e.g. "docs/plans/**") matches any depth without special-casing.

    A LEADING `**/` is the one case fnmatch gets wrong for this purpose: it translates to a
    pattern requiring at least one `/`, so "**/*.py" missed repo-ROOT files like setup.py while
    the checks gated on it (validate_cc_limits) scan the root. Retry with the leading `**/`
    stripped so it also matches zero directories -- the recall-safe direction.
    """
    if fnmatch.fnmatch(path, glob):
        return True
    return glob.startswith("**/") and fnmatch.fnmatch(path, glob[3:])


def _should_run_in_pre(pre_globs: tuple[str, ...] | None, changed_paths, derivation_ok: bool) -> bool:
    """Decide whether a --pre gated check should run (VTS-09, dec-55/dec-135/dec-153 fail-closed).

    True (run) when: the check is ungated (pre_globs is None), the diff derivation failed or
    returned something unexpected (derivation_ok is False), the derived changed-path set is
    empty (a no-diff or derivation-blind-spot branch state), or at least one changed path
    matches one of the check's globs. False (skip) ONLY on a successful, non-empty derivation
    with zero matches -- never silently skip on doubt.
    """
    if pre_globs is None or not derivation_ok or not changed_paths:
        return True
    return any(_pre_glob_match(path, glob) for path in changed_paths for glob in pre_globs)


def _repository_steps() -> ModuleType | None:
    """The steps and modes only this repository has; None where that module does not ship."""
    if importlib.util.find_spec(_REPOSITORY_STEPS) is None:
        return None
    return importlib.import_module(_REPOSITORY_STEPS)


def _enable_range_legs(failed: list[str]) -> None:
    try:
        importlib.import_module(_REPOSITORY_STEPS).enable_range_legs()
    except Exception:  # noqa: BLE001 -- fail closed: one attributed label, the tier runs without legs
        failed.append("[range legs] load failed")


def run_python_checks(failed: list[str]) -> None:
    """Dispatch the ENTIRE full (default) tier by iterating registry.full_sequence() -- every
    check and non-check scaffold step, from lint through the all-files precommit run. This is
    the sole source of full-tier order: main() calls this once and does not hand-dispatch any
    of these steps itself, so registry.py stays the single place that adding/reordering a
    full-tier check touches.
    """

    def _scaffold_lint() -> None:
        run_lint_checks(failed)

    def _scaffold_unit_tests() -> None:
        with suite_temp_root():
            _common.invoke_step("Unit tests + coverage", _build_unit_test_cmd(), failed)

    def _scaffold_dependency_health() -> None:
        run_dependency_checks()

    def _scaffold_precommit_all_files() -> None:
        run_precommit_checks(failed, all_files=True)

    scaffold_fns: dict[str, Callable[[], None]] = {
        "lint": _scaffold_lint,
        "unit_tests": _scaffold_unit_tests,
        "dependency_health": _scaffold_dependency_health,
        "precommit_all_files": _scaffold_precommit_all_files,
    }

    if repository := _repository_steps():
        scaffold_fns |= {name: functools.partial(step, failed) for name, step in repository.STEPS.items()}

    if os.environ.get(_common.FULL_TIER_PREV_ENV, "").strip():
        validation_result.run_scaffold("range_legs_load", failed, lambda: _enable_range_legs(failed))

    for step in registry.full_sequence():
        if step.kind == "check":
            _dispatch_check(step.name, failed)
        elif step.name in scaffold_fns:
            validation_result.run_scaffold(step.name, failed, scaffold_fns[step.name])
        else:
            failed.append(f"[{step.name}] the full tier names this step and nothing defines it")


def main() -> None:
    # Recursion guard: validate.py spawns pytest, which may collect tests that
    # import/call validate.py again.  _VALIDATE_DEPTH prevents infinite loops.
    depth = int(os.environ.get("_VALIDATE_DEPTH", "0"))
    if depth >= 1:
        print(f"[SKIP] validate.py recursion detected (depth={depth}). Exiting.")
        sys.exit(0)
    os.environ["_VALIDATE_DEPTH"] = str(depth + 1)

    if os.environ.get("PYTEST_CURRENT_TEST"):
        print("[SKIP] validate.py invoked from within a pytest run (PYTEST_CURRENT_TEST set). Exiting.")
        sys.exit(0)

    parser = argparse.ArgumentParser(description="Local CI validation. Run before every commit.", allow_abbrev=False)
    parser.add_argument(
        "--pre",
        action="store_true",
        help="Run diff-aware lint/format/mypy/pytest + prompt validation only. Skips terraform and dependencies. "
        "Use for per-step validation during implementation. Subject to a 5-minute wall-clock budget. "
        "Outside GitHub Actions it re-executes in the CI-shaped fast-tier environment.",
    )
    parser.add_argument(
        "--full-env",
        action="store_true",
        help="Run --pre in the current interpreter instead of the CI-shaped environment; the result does not predict PR CI.",
    )
    parser.add_argument(
        "--verifier-coverage",
        "--coverage",
        dest="verifier_coverage",
        action="store_true",
        help="Report scope files lacking verifier coverage (advisory; exits 0 unconditionally). "
        "--coverage is a deprecated alias for --verifier-coverage.",
    )
    if repository := _repository_steps():
        repository.add_modes(parser)
    parser.add_argument(
        "--ignore-budget",
        action="store_true",
        help="Skip the 5-minute fast-tier budget assertion. Emergency escape hatch only. "
        "Disallowed when CI=true. Bypass is audited via ops_data_portal.",
    )
    parser.add_argument(
        "--ignore-budget-reason",
        default=None,
        metavar="TEXT",
        help="Optional reason for bypassing the budget assertion (captured in the bypass audit rec).",
    )
    parser.add_argument(
        "--update-sloc-budgets",
        action="store_true",
        help="Requires a feature branch (refused on main, like every validate.py invocation). "
        "Regenerate ontheloop/checks/sloc_budgets.yaml from the current tree (downward-only ratchet): "
        "lowers shrunk budgets, drops files now <=500. Never raises an existing budget and never "
        "seeds a newly-oversized file (Decision 128) -- decompose it, or register it manually with "
        "a `# raise-approved: dec-NNN` marker.",
    )
    args = parser.parse_args()
    if args.pre and (args.full_env or args.ignore_budget):
        from scripts.checks.deps import fast_tier_env  # noqa: PLC0415

        print(fast_tier_env.FULL_ENV_BANNER)

    repository_mode = repository.selected_mode(args) if repository else None
    full_started_at: str | None = None
    if not any((args.pre, args.verifier_coverage, repository_mode, args.update_sloc_budgets)):
        full_started_at = validation_result.utc_now()
        validation_result.clear()

    # CI guard: --ignore-budget is forbidden in CI environments
    if args.ignore_budget and os.environ.get("CI") == "true":
        print("[ERROR] --ignore-budget cannot be used in CI. The escape hatch is for local sessions only.")
        sys.exit(1)

    # Branch guard (skip in CI to allow running from CI environments)
    if os.environ.get("CI") != "true":
        result = _common.run(
            ["git", "branch", "--show-current"], capture_output=True, text=True, encoding="utf-8", cwd=_common.ROOT
        )
        if result.stdout.strip() == "main":
            print("\n[ERROR] validate.py refused to run on 'main'.")
            print("Create a feature branch first: git checkout -b agent/{slug}")
            sys.exit(1)

    failed: list[str] = []

    # --verifier-coverage: advisory verifier-coverage report, then exit 0 (--coverage: deprecated alias)
    if args.verifier_coverage:
        if "--coverage" in sys.argv:
            print("[DEPRECATED] --coverage is a deprecated alias; use --verifier-coverage instead.")
        run_coverage_check()
        sys.exit(0)

    # --update-sloc-budgets: regenerate the SLOC budget registry and exit
    if args.update_sloc_budgets:
        # Deferred import (Decision 169): a module-level import here would make this file eagerly
        # import a check-defining module, which the import-closure verification gate forbids.
        from scripts.checks.sloc.sloc_limits import _update_sloc_budgets  # noqa: PLC0415

        _update_sloc_budgets()
        sys.exit(0)

    if repository and repository_mode:
        repository.run_mode(repository_mode, failed)
        print(f"\n=== Validation Summary (scope: {repository_mode}) ===")
        if not failed:
            print("All checks passed.")
            sys.exit(0)
        validation_result.print_failure_summary(failed)
        sys.exit(1)

    # --pre: diff-aware lint/format/mypy/affected-set pytest (Decision 135) + prompt validation, with 5-min budget
    if args.pre:
        _t0 = time.monotonic()
        print("Pre mode: diff-aware lint/format/mypy/pytest and prompt validation.")

        changed = _common.get_changed_files()
        diff_manifest = list(changed)
        changed_py = [f for f in changed if f.endswith(".py")]
        # Live, cacheless, strictly-additive affected-set selection (Decision affected-set-
        # selection, amends Decision 73's 2nd amendment): upgrades the edited-set (test files
        # literally in the diff) to a per-run affected-set (tests AFFECTED by the diff), so a
        # source-only PR -- or a test broken by a change it does not itself contain -- is
        # caught pre-merge. Feeds the SAME pytest_diff scaffold below (preferred inline path --
        # touches neither scripts/checks/registry.py nor the frozen pre-sequence scaffold
        # baseline). status_entries is a SEPARATE diff surface from `changed` above (includes
        # deletions + untracked new files, rec-2638) -- get_changed_files()'s own contract for
        # its existing callers (lint/mypy/precommit/coverage) is unchanged. Defensively unioned
        # with `changed` (assumed status "M") so the two independent git reads never silently
        # diverge on which paths are in scope for selection.
        #
        # Deferred (function-scope) import: scripts.checks.deps.affected_tests imports networkx
        # at its own module scope, and this is the ONLY place these two names are used --
        # importing eagerly at validate.py's module scope would break --terraform-only, whose CI
        # job installs only pyyaml+pydantic (see the facade-import block's comment above).
        from scripts.checks.deps.affected_tests import (  # noqa: PLC0415
            derive_affected_tests,
            emit_manifest,
        )

        status_entries = _common.get_status_aware_diff()
        _status_paths = {path for _, path in status_entries}
        for f in changed:
            if f not in _status_paths:
                status_entries.append(("M", f))
        _affected_selection = derive_affected_tests(status_entries, repo_root=_common.ROOT)
        changed_tests = _affected_selection["selected"]
        emit_manifest(_affected_selection["manifest"])

        # derive_affected_tests() degrades to the edited-set on any internal error and records it
        # as manifest['fallback']. That is loud inside the derivation but was never surfaced in
        # the summary an operator (or the CI step log) reads, so a persistent derivation bug
        # could hold the gate at pre-Decision-135 recall indefinitely while still exiting 0.
        _selection_fallback = bool(_affected_selection["manifest"].get("fallback", False))
        if _selection_fallback:
            print(
                "\nWARNING: AFFECTED-SET SELECTION DEGRADED -- derivation fell back to the edited-set "
                f"({len(changed_tests)} test file(s)); tests affected by this diff but not IN it are NOT "
                f"gated pre-merge on this run. Reason: {_affected_selection['manifest'].get('fallback_reason', 'unknown')}"
            )

        def _scaffold_lint() -> None:
            run_lint_checks(failed, files=changed)

        budget_run = BudgetRun(
            started_at=_t0,
            diff_manifest=diff_manifest,
            changed_tests=changed_tests,
            manifest=_affected_selection["manifest"],
            selection_fallback=_selection_fallback,
            ignore_budget=args.ignore_budget,
            ignore_budget_reason=args.ignore_budget_reason,
        )

        def _scaffold_precommit_changed() -> None:
            # Decision 208: capture the OBSERVED escalation decision run_precommit_checks actually
            # applied, so the budget scaffold reads the applied fact instead of re-evaluating the
            # predicate with a second git show. assert_budget's `is True` guards against a mocked scaffold's
            # truthy MagicMock ever counting.
            budget_run.precommit_escalated = run_precommit_checks(failed, all_files=False, files=changed)

        def _scaffold_mypy_diff() -> None:
            if changed_py:
                print("\n=== Type check (mypy -- informational) ===")
                mypy_result = _common.run(
                    [_common.PYTHON, "-m", "mypy", "--follow-imports=silent"] + changed_py,
                    cwd=_common.ROOT,
                    env=import_env(_common.ROOT, require_source_roots(_common.ROOT), "MYPYPATH"),
                )
                if mypy_result.returncode != 0:
                    print("mypy: type errors found in changed files (informational - not blocking). Fix progressively.")

        def _scaffold_pytest_diff() -> None:
            from scripts.checks.misc.validate_diff_coverage import measuring_changed_files  # noqa: PLC0415

            with measuring_changed_files(failed), suite_temp_root():
                run_pytest_diff(changed_tests, failed)

        scaffold_fns = {
            "lint": _scaffold_lint,
            "precommit_changed": _scaffold_precommit_changed,
            "mypy_diff": _scaffold_mypy_diff,
            "pytest_diff": _scaffold_pytest_diff,
            "verifier_coverage_report": lambda: run_coverage_check(changed),
            "budget_assertion": lambda: assert_budget(budget_run),
        }

        # pre_globs gate derivation (VTS-09): reuse the already-built status-aware diff:
        # fail-closed on any derivation error (dec-135) -- an exception here must never
        # silently skip a gated check, so _gate_derivation_ok flips to False and
        # _should_run_in_pre runs everything regardless of glob match.
        try:
            _gate_changed_paths = {path for _, path in status_entries}
            _gate_derivation_ok = True
        except Exception as exc:
            _gate_changed_paths = set()
            _gate_derivation_ok = False
            print(f"pre_globs: diff derivation failed ({exc}); running all gated checks (fail-closed).")

        for step in repository.with_early_reads(registry.pre_sequence()) if repository else registry.pre_sequence():
            step_t0 = time.monotonic()
            if step.kind == "check":
                if _should_run_in_pre(step.pre_globs, _gate_changed_paths, _gate_derivation_ok):
                    _dispatch_check(step.name, failed)
                else:
                    print(f"skipped-by-glob: {step.name}")
            else:
                validation_result.run_scaffold(step.name, failed, scaffold_fns[step.name])
            budget_run.phase_times[step.name] = time.monotonic() - step_t0

        print("\n=== Validation Summary (scope: pre) ===")
        if not failed:
            print("All checks passed.")
            sys.exit(0)
        else:
            validation_result.print_failure_summary(failed)
            print("\nFix all failures before committing.")
            sys.exit(1)

    scope = "all"

    # Full (default) tier: run_python_checks() dispatches the ENTIRE registry.full_sequence()
    # (every check + scaffold step, lint through the all-files precommit run) -- see its
    # docstring. There is no separate hand-dispatched block here; registry.py is the sole
    # source of full-tier order.
    run_python_checks(failed)

    print(f"\n=== Validation Summary (scope: {scope}) ===")
    if not failed:
        print("All checks passed.")
        validation_result.write_completed_visible(
            started_at=full_started_at or validation_result.utc_now(), exit_code=0, failed_checks=[]
        )
        sys.exit(0)
    else:
        validation_result.print_failure_summary(failed)
        print("\nFix all failures before committing.")
        validation_result.write_completed_visible(
            started_at=full_started_at or validation_result.utc_now(), exit_code=1, failed_checks=failed
        )
        sys.exit(1)


def _entrypoint() -> None:
    # Kept out of main(): many tests drive main() with --pre and every environment guard stripped.
    from scripts.checks.deps import fast_tier_env  # noqa: PLC0415

    fast_tier_env.reexec_pre_if_needed(sys.argv, os.environ)
    with fast_tier_env.collector_off_for_pre(sys.argv):
        main()


if __name__ == "__main__":
    _entrypoint()
