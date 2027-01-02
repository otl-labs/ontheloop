"""The fast tier's budget assertion: the trailing `budget_assertion` step of `validate --pre` (Decisions 73, 182, 208).

validate.py measures the run and fills a BudgetRun; this module splits the time, asks selection_budget for the verdict, prints
it, files the breach or bypass rec, records the verdict in the selection manifest and exits non-zero on a hard fail. Every
number lives in scripts/checks/deps/selection_budget.py.
"""

from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass, field

from scripts.checks import _common
from scripts.checks._budget_recs import _file_budget_breach_rec, _file_budget_bypass_rec, build_budget_record
from scripts.checks.deps import module_cost_table, runner_speed, selection_budget

# Bound, never restated: the fast tier's FLOOR total (the two budgets' sum) and the derived forced-run ceiling.
_FAST_TIER_BUDGET_SECONDS = selection_budget.FLOOR_TOTAL_SECONDS
_FORCED_FULL_SUITE_CEILING_SECONDS = selection_budget.CEILING_SECONDS

# Above this many times slower than usual, the machine alone can push an ordinary change past the non-test budget.
_SLOW_MACHINE = 1.2
_WHOLE_NUMBER = re.compile(r"[1-9][0-9]*")
_REPOSITORY = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
_FIX_THE_COMPONENT = (
    "Fix the named component, or re-derive the budget by amendment against the recorded static_s series -- never by a "
    "bypass flag."
)


@dataclass
class BudgetRun:
    """What one --pre run measured. phase_times and precommit_escalated fill in as its steps run."""

    started_at: float
    diff_manifest: list[str]
    changed_tests: list[str]
    manifest: dict
    selection_fallback: bool
    ignore_budget: bool
    ignore_budget_reason: str | None
    phase_times: dict[str, float] = field(default_factory=dict)
    precommit_escalated: bool = False


def _mirror_budget_notice_to_summary(title: str, message: str) -> None:
    """Print a budget-gate notice and mirror it to CI's step summary (Decision 153). No rec, no exit."""
    print(message)
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(f"\n## {title}\n\n{message}\n")


def _next_step(reading: dict | None, non_test_s: float) -> str:
    """What to do about a non-test breach: one re-run when the machine alone explains it, else fix the checks.

    The verdict is already final and the budget is the same on every attempt; a later attempt is never told to re-run. A
    run that GitHub's three variables do not name whole gets the plain sentence, never a command with a gap in it.
    """
    slowness = runner_speed.slowness(reading)
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not (_REPOSITORY.fullmatch(repository) and _WHOLE_NUMBER.fullmatch(run_id) and _WHOLE_NUMBER.fullmatch(attempt)):
        return _FIX_THE_COMPONENT
    if slowness is None or slowness <= _SLOW_MACHINE:
        return _FIX_THE_COMPONENT
    usual_s = non_test_s / slowness
    if usual_s > selection_budget.NON_TEST_BUDGET_SECONDS:
        return _FIX_THE_COMPONENT
    slow = (
        f"SLOW MACHINE: this runner was {slowness:.2f} times slower than usual; at usual speed this half takes about "
        f"{usual_s:.0f}s. "
    )
    if attempt != "1":
        return f"{slow}This is already attempt {attempt}, so do not re-run it again. {_FIX_THE_COMPONENT}"
    return (
        f"{slow}Change nothing and re-run the failed job once, when the whole run has finished: "
        f"gh api -X POST repos/{repository}/actions/runs/{run_id}/rerun-failed-jobs\n"
        "The re-run gets another machine and the same budget. The machine explains a pass then, so it is not a flaky "
        "check. If it fails here again, fix the checks."
    )


def _record_budget_outcome(
    run: BudgetRun,
    verdict: selection_budget.BudgetVerdict,
    elapsed: float,
    dominant_phase: str | None,
    extra_keys: dict,
) -> None:
    """Attach this run's budget verdict to the selection manifest and re-write it locally.

    The artifact ci.yml's pr-validate job already uploads
    (logs/debug/selection-manifest.json, at `if: always()`) then carries a machine-readable
    budget record alongside `timings` -- so the CI breach population becomes enumerable
    with zero new workflow YAML and zero credential surface. The `within_budget` row is
    what makes it a denominator rather than only an alarm.

    NOT written on every --pre run: only when this trailing scaffold is REACHED. The CI
    hard-reject of --ignore-budget above, or an abort in an earlier phase, leaves the
    manifest with no `budget` key at all -- a distinguishable "run aborted" third state.
    The best-effort S3 copy is uploaded on emit_manifest's first write and so never
    carries this block; see write_manifest's docstring.

    The split's seven extra keys (Decision 182) are merged into build_budget_record's
    returned dict HERE, at this call site: build_budget_record keeps exactly its existing
    six keyword arguments and scripts/checks/_budget_recs.py stays byte-identical, while the
    manifest budget block still carries n_selected / static_s / test_s / replay_s /
    unattributed_s / phase_count / waiver_cause.

    Decision 55 loud-skip: an observability write must never decide a gate's exit code, so
    every failure here (write_manifest's own OSError leg included) is caught and printed.
    """
    from scripts.checks.deps.affected_tests import write_manifest  # noqa: PLC0415 -- imports networkx

    try:
        record = build_budget_record(
            outcome=verdict.outcome,
            elapsed_s=elapsed,
            limit_s=verdict.limit_s,
            dominant_phase=dominant_phase,
            diff_manifest=run.diff_manifest,
            phase_times=run.phase_times,
        )
        record.update(extra_keys)
        run.manifest["budget"] = record
        write_manifest(run.manifest)
    except Exception as exc:  # noqa: BLE001 -- Decision 55: never alters the budget verdict
        print(f"Selection manifest: budget-block write failed -- loud skip (Decision 55): {exc!r}")


def assert_budget(run: BudgetRun) -> None:
    """Assert the fast tier's THREE budgets (Decision 208, amending Decision 182).

    An absolute NON-TEST half, where Decision 73's anti-drift rationale applies; a
    MEASURED-COST test-execution allowance, priced from a per-module cost table read at
    the merge-base; and a governed PRE-COMMIT ESCALATION allowance, carved out of the
    non-test half only when this run actually escalated. All three are defined, bounded and
    dispatched in scripts/checks/deps/selection_budget.py; this scaffold measures, renders
    and exits. The non-test half is asserted BY SUBTRACTION on the whole remaining half
    (elapsed minus the one subtracted test phase, minus the escalation carve-out), so
    unattributed time and the replay phase are governed at the non-test budget rather than
    only at the ceiling, and a routine escalation no longer inflates the unwaivable half.
    """
    elapsed = time.monotonic() - run.started_at
    dominant_phase = max(run.phase_times, key=lambda phase: run.phase_times[phase]) if run.phase_times else None
    static_s, test_s, replay_s, unattributed_s = selection_budget.split_phase_times(run.phase_times, elapsed)
    n_selected = len(run.changed_tests)

    # Decision 208: the observed fact run_precommit_checks itself applied, never
    # re-evaluated -- `is True` guards against a mocked scaffold's truthy MagicMock, and a
    # phase that never ran (precommit_changed absent from _precommit_escalated) is False,
    # fail-closed per Decision 153 point 2.
    precommit_escalated = run.precommit_escalated is True
    escalation_s = selection_budget.escalation_carve_out(run.phase_times, precommit_escalated=precommit_escalated)
    non_test_s = elapsed - test_s - escalation_s

    cost_table_read = module_cost_table.read_at_base_ref(_common.ROOT)
    cost_s: float | None = None
    if cost_table_read.status == "ok":
        cost_s = module_cost_table.selection_cost(run.changed_tests, cost_table_read, _common.ROOT)

    # Decision 153's fail-closed reads, both unchanged: _empty_manifest defaults
    # full_suite_forced to False, and a derivation fallback collapses the breadth allowance
    # to its base, so a degraded selection still hard-fails and gets no breadth relief.
    # Decision 208 point 1: an `unreadable` merge-base read is the SAME kind of degraded
    # derivation (Decision 55) -- it also collapses the allowance to TEST_BASE_SECONDS,
    # never falling through to the more permissive legacy breadth rule.
    derivation_ok = not run.selection_fallback and cost_table_read.status != "unreadable"
    verdict = selection_budget.classify(
        non_test_s=non_test_s,
        static_s=static_s,
        test_s=test_s,
        replay_s=replay_s,
        elapsed=elapsed,
        n_selected=n_selected,
        forced=bool(run.manifest.get("full_suite_forced", False)),
        derivation_ok=derivation_ok,
        bypass=bool(run.ignore_budget),
        census=selection_budget.count_test_modules(_common.ROOT),
        cost_s=cost_s,
    )
    extra_keys = selection_budget.budget_extra_keys(
        n_selected=n_selected,
        static_s=static_s,
        test_s=test_s,
        replay_s=replay_s,
        unattributed_s=unattributed_s,
        phase_count=len(run.phase_times),
        waiver_cause=verdict.waiver_cause,
        precommit_escalated=precommit_escalated,
        escalation_s=escalation_s,
        cost_s=cost_s,
        cost_table_status=cost_table_read.status,
    )
    extra_keys["runner_speed"] = runner_speed.measure()
    predicted_low, predicted_high = selection_budget.predict_ci_elapsed(n_selected, cost_s=cost_s)
    print(
        f"\nSelection breadth: {n_selected} test module(s) selected; test-execution allowance "
        f"{verdict.allowance_s:.0f}s, non-test budget {selection_budget.NON_TEST_BUDGET_SECONDS:.0f}s "
        f"(escalation carve-out {escalation_s:.1f}s of {selection_budget.PRECOMMIT_ESCALATION_ALLOWANCE_SECONDS:.0f}s "
        f"allowance). CI-predicted elapsed {predicted_low:.0f}-{predicted_high:.0f}s. This run's local wall "
        f"clock ({elapsed:.1f}s: non-test {non_test_s:.1f}s, test {test_s:.1f}s) is ADVISORY -- local "
        "hardware is not the CI runner, though the same assertions are applied to it. Cost table: "
        f"{cost_table_read.status}."
    )
    if extra_keys["cost_ratio"] is not None and extra_keys["cost_ratio"] > selection_budget.RECORDED_K_MIN:
        print(
            f"ADVISORY: this run's cost ratio ({extra_keys['cost_ratio']:.3f}) exceeds the recorded envelope "
            f"(RECORDED_K_MIN {selection_budget.RECORDED_K_MIN:.3f}) -- feeds the next coefficient derivation."
        )
    if verdict.hard_fail and run.selection_fallback:
        print(
            "\nNOTE: this run's affected-set derivation fell back to the edited-set, so the "
            "pytest scope it just ran is not the scope this diff should have run -- read the "
            "phase attribution below as degraded, not as ordinary drift."
        )

    if verdict.outcome == "non_test_breach":
        # Branch 1, evaluated before every waiver: rec-free BY DESIGN (the outcome is
        # deliberately outside _budget_recs._REC_FILING_OUTCOMES, whose breach wording names
        # a limit this run was never judged against), so the reporting obligation is
        # discharged through the OTHER channel -- a titled CI step-summary section, exactly
        # as Decision 153 point 3 requires of a deliberately rec-free arm.
        _mirror_budget_notice_to_summary(
            "Fast-tier non-test budget breached",
            f"ERROR: Fast tier exceeded budget (non-test budget: {verdict.limit_s / 60:.1f} min). "
            f"Non-test half: {non_test_s:.1f}s of {elapsed:.1f}s elapsed -- static {static_s:.1f}s, "
            f"{selection_budget.REPLAY_PHASE_NAME} {replay_s:.1f}s (its own ratified allowance is "
            f"{selection_budget.REPLAY_ALLOWANCE_SECONDS:.0f}s), unattributed {unattributed_s:.1f}s, "
            f"escalation carve-out {escalation_s:.1f}s of "
            f"{selection_budget.PRECOMMIT_ESCALATION_ALLOWANCE_SECONDS:.0f}s allowance already applied. "
            f"Dominant non-test phase: {selection_budget.dominant_non_test_phase(run.phase_times) or 'unknown'}.\n"
            "This half is UNWAIVABLE: no bypass, forced-scope, breadth or fallback path reaches it. "
            f"{_next_step(extra_keys['runner_speed'], non_test_s)}",
        )
        _record_budget_outcome(run, verdict, elapsed, dominant_phase, extra_keys)
        sys.exit(1)
    elif verdict.outcome == "bypass":
        _file_budget_bypass_rec(elapsed, run.diff_manifest, run.ignore_budget_reason, dominant_phase)
        _record_budget_outcome(run, verdict, elapsed, dominant_phase, extra_keys)
        print(f"\nBudget assertion skipped (--ignore-budget). Elapsed: {elapsed / 60:.1f} min.")
    elif verdict.outcome == "forced_waived":
        # Decision 153: a root-conftest change deterministically forces full-suite scope
        # (Decision 135/VTS-03) and is a self-identified, already-diagnosed cause -- not
        # drift. Unchanged, with one stated subordination: the unwaivable non-test arm above
        # outranks it, so a forced run whose NON-TEST half has drifted no longer gets it.
        _mirror_budget_notice_to_summary(
            "Fast-tier budget waived (forced full-suite scope)",
            "budget waived: full-suite scope forced by root-conftest change. "
            f"Elapsed: {elapsed / 60:.1f} min (forced-run ceiling: "
            f"{_FORCED_FULL_SUITE_CEILING_SECONDS / 60:.0f} min). Dominant phase: "
            f"{dominant_phase or 'unknown'}. No breach rec filed -- this is a "
            "deterministic, already-diagnosed full-suite run, not drift.",
        )
        _record_budget_outcome(run, verdict, elapsed, dominant_phase, extra_keys)
    elif verdict.outcome == "forced_ceiling_breach":
        _mirror_budget_notice_to_summary(
            "Fast-tier forced-run ceiling breached",
            "ERROR: Fast tier exceeded budget (forced-run ceiling: "
            f"{_FORCED_FULL_SUITE_CEILING_SECONDS / 60:.0f} min) -- the forced full-suite run "
            f"exceeded the forced-run ceiling. Elapsed: {elapsed / 60:.1f} min. Dominant phase: "
            f"{dominant_phase or 'unknown'}.\n"
            "The forced full suite itself is now the problem, not the gate -- "
            "open a planning session (Decision 153 reversal condition (b)).",
        )
        _record_budget_outcome(run, verdict, elapsed, dominant_phase, extra_keys)
        sys.exit(1)
    elif verdict.outcome == "breach":
        _file_budget_breach_rec(elapsed, run.diff_manifest, dominant_phase)
        _record_budget_outcome(run, verdict, elapsed, dominant_phase, extra_keys)
        print(
            f"\nERROR: Fast tier exceeded budget (test-execution allowance: "
            f"{verdict.limit_s / 60:.1f} min for {n_selected} selected module(s)). Test half: "
            f"{test_s:.1f}s of {elapsed:.1f}s elapsed. Dominant phase: {dominant_phase or 'unknown'}.\n"
            "This tier has grown beyond its design contract. Either:\n"
            "  1. Move the slow check to the full tier, or\n"
            "  2. Optimise the check, or\n"
            "  3. Open a planning session to revise this budget (requires Decision Record)."
        )
        sys.exit(1)
    elif verdict.outcome == "breadth_waived":
        # The SECOND measured cause (Decision 182): a test half above the base, explained by
        # measured selection breadth rather than by drift. Loud and attributable, to the same
        # bar Decision 153 point 1 sets for the forced waiver, and recorded as an explicit
        # waiver_cause in the manifest rather than by overloading a boolean.
        _mirror_budget_notice_to_summary(
            "Fast-tier test budget waived (selection breadth)",
            f"budget waived: waiver_cause selection_breadth -- this diff selected {n_selected} test "
            f"module(s), so the test-execution allowance is {verdict.allowance_s:.0f}s and the measured "
            f"test half is {test_s:.1f}s. Non-test half: {non_test_s:.1f}s against an unwaived "
            f"{selection_budget.NON_TEST_BUDGET_SECONDS:.0f}s. No breach rec filed -- this is measured "
            "breadth, not drift.",
        )
        _record_budget_outcome(run, verdict, elapsed, dominant_phase, extra_keys)
    else:
        _record_budget_outcome(run, verdict, elapsed, dominant_phase, extra_keys)
