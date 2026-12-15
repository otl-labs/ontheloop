"""Entry literals for the misc domain's registered checks (Decision 169, amends Decision 104).

Bare string-literal module=/attr= pairs only -- see docs/contracts/check-manifest.yaml. Aggregated
by scripts/checks/registry.py; never imported by scripts/validate.py directly.
"""

from __future__ import annotations

from scripts.checks._schema import COMMON_GLOBS, Entry

ENTRIES: tuple[Entry, ...] = (
    Entry(
        name="validate_invariants",
        module="scripts.checks.misc.validate_invariants",
        attr="validate_invariants",
        pre=True,
        pre_globs=("scripts/**",),
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_test_coverage",
        module="scripts.checks.misc.validate_test_coverage",
        attr="validate_test_coverage",
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_coverage_baseline_edits",
        module="scripts.checks.misc.coverage_baseline",
        attr="validate_coverage_baseline_edits",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_scheduled_agent_logs",
        module="scripts.checks.misc.validate_scheduled_agent_logs",
        attr="validate_scheduled_agent_logs",
    ),  # tier-demotion-approved: dec-302 retired with the scheduled agents (Decision 302 cl.2)
    Entry(
        name="validate_ghas_probe",
        module="scripts.checks.misc.validate_ghas_probe",
        attr="validate_ghas_probe",
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_persona_verdict_egress",
        module="scripts.checks.misc.validate_persona_verdict_egress",
        attr="validate_persona_verdict_egress",
        pre=True,
        pre_globs=(
            ".github/workflows/persona-verdict*.yml",
            "config/persona_verdict_egress.yaml",
            "scripts/checks/misc/validate_persona_verdict_egress.py",
            "scripts/checks/misc/_persona_verdict_container.py",
            "scripts/checks/misc/_persona_verdict_bucket.py",
            "scripts/checks/iam_tf/_account_names.py",
            "terraform/personal/account_names.tf",
            "scripts/checks/misc/_persona_verdict_floor.py",
            "scripts/personas/keyed_sequence.py",
            "scripts/checks/ci_guards/validate_project_region.py",
            "docs/contracts/inference-provider.yaml",
            *COMMON_GLOBS,
            "scripts/checks/registry.py",
        ),
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_ducklake_version_lockstep",
        module="scripts.checks.misc.validate_ducklake_version_lockstep",
        attr="validate_ducklake_version_lockstep",
        pre=True,
        full_segment="full_after_lint",
    ),
    # PLAN-premerge-diff-coverage-gate: pre-tier-only, deliberately NO full_segment. `misc` sits
    # in full_after_lint, which the full-tier skeleton runs BEFORE the unit_tests scaffold -- a
    # full-tier leg here would dispatch before any coverage artifact exists and be permanently
    # skipped (the silent-vacuity shape this plan exists to avoid). `misc` is also absent from
    # every later segment's _FULL_SEGMENT_DOMAIN_ORDER tuple, so registering one there would fail
    # OD-0. Precedent for this exact shape: validate_sloc_budget_raises, validate_prose_budget_
    # raises (both pre=True, no full_segment) -- NOT validate_terraform_try, which is unsequenced
    # (pre=False, no full_segment) and would never dispatch at all, and NOT validate_vp_replay,
    # which DOES carry full_segment="full_after_lint" despite living in this same tier shape.
    Entry(
        name="validate_diff_coverage",
        module="scripts.checks.misc.validate_diff_coverage",
        attr="validate_diff_coverage",
        pre=True,
    ),
    # PLAN-sensitive-value-detectors: both run every tier (a few hundred regex calls), no pre_globs.
    Entry(
        name="validate_detector_ratchet",
        module="scripts.checks.misc.sensitive_value_detectors",
        attr="validate_detector_ratchet",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_detector_registry_edits",
        module="scripts.checks.misc.sensitive_value_detectors",
        attr="validate_detector_registry_edits",
        pre=True,
        full_segment="full_after_lint",
    ),
    # PLAN-ci-rca-coverage-table: ungated (no pre_globs) so renaming any file ci-rca.yml references fails the PR.
    Entry(
        name="validate_ci_rca_coverage",
        module="scripts.checks.misc.validate_ci_rca_coverage",
        attr="validate_ci_rca_coverage",
        pre=True,
        full_segment="full_after_lint",
    ),
    # PLAN-scheduling-port-adapter-choice (rec-5970, Decision 297).
    Entry(
        name="validate_schedule_register",
        module="scripts.checks.misc.validate_schedule_register",
        attr="validate_schedule_register",
        pre=True,
        pre_globs=(
            *COMMON_GLOBS,
            "scripts/checks/registry.py",
            ".github/workflows/**",
            "config/lambda/scheduled_workflow_dispatcher/**",
            "docs/contracts/ports.yaml",
            "docs/contracts/project-configuration.yaml",
            "ontheloop/project.yaml",
            "scripts/checks/misc/validate_schedule_register.py",
            "scripts/settings/**",
            "scripts/paths/**",
        ),
        full_segment="full_after_lint",
    ),
    # PLAN-agent-surface-registry (rec-6100): the review_by calendar leg is full tier only (Decision 210 cl.3 precedent).
    Entry(
        name="validate_capture_coverage",
        module="scripts.checks.misc.validate_capture_coverage",
        attr="validate_capture_coverage",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_capture_review_by",
        module="scripts.checks.misc.validate_capture_coverage",
        attr="validate_capture_review_by",
        full_segment="full_after_lint",
    ),
)
