"""Entry literals for the decisions domain's registered checks (Decision 169, amends Decision 104).

Bare string-literal name=/module= pairs only -- see docs/contracts/check-manifest.yaml. Aggregated
by scripts/checks/registry.py; never imported by scripts/validate.py directly.

Every gated Entry's pre_globs must cover the check's whole transitive first-party import closure,
which is why each one carries scripts/checks/_common.py and scripts/checks/registry.py: both are
module-scope imports of every check here AND are consumed at call time (_common.ROOT / diff
helpers, registry.examined()/skipped() accounting), so a semantic change to either can redden a
check body without any domain file in the diff. The rest of the scripts/checks/ spine
(_schema.py, sibling domains' _manifest.py, the package __init__) is deliberately NOT globbed: a
break there fails registry -> scripts/validate.py at IMPORT time, so the whole --pre run crashes
red before any gate is consulted.
"""

from __future__ import annotations

from scripts.checks._schema import COMMON_GLOBS, REGISTRY_GLOBS, Entry

ENTRIES: tuple[Entry, ...] = (
    Entry(
        name="validate_decisions_size",
        module="scripts.checks.decisions.validate_decisions_size",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_delegated_key_changes",
        module="scripts.checks.decisions.validate_delegated_key_changes",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_decisions_index_freshness",
        module="scripts.checks.decisions.validate_decisions_index_freshness",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_decision_entry_conformance",
        module="scripts.checks.decisions.validate_decision_entry_conformance",
        pre=True,
        pre_globs=(
            "role:decisions",
            "role:decisions_archive",
            "docs/contracts/decision-entry.yaml",
            "docs/contracts/decision-compaction.yaml",
            "docs/contracts/decision-kind.yaml",
            "docs/contracts/north-star.yaml",
            "scripts/decisions_md.py",
            "scripts/north_star_models.py",
            "scripts/checks/decisions/**",
            *COMMON_GLOBS,
            *REGISTRY_GLOBS,
        ),
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_decision_append_only",
        module="scripts.checks.decisions.append_only_rule",
        pre=True,
        pre_globs=(
            "role:decisions",
            "role:decisions_archive",
            "scripts/decisions_md.py",
            "scripts/preflight/decision_conditions.py",
            "scripts/preflight/corpus_measures.py",
            "scripts/contract_rules.py",
            "scripts/platform_roadmap_gate_rules.py",
            "scripts/platform_roadmap_models.py",
            "scripts/platform_roadmap_state.py",
            "scripts/roadmap/roadmap_archive.py",
            "scripts/checks/decisions/**",
            *COMMON_GLOBS,
            *REGISTRY_GLOBS,
        ),
    ),
    Entry(
        name="validate_supersession_annotations",
        module="scripts.checks.decisions.validate_supersession_annotations",
        # Promoted into --pre; this Entry is the authority.
        pre=True,
        pre_globs=(
            "scripts/checks/_decision_chain.py",
            "role:decisions",
            "role:decisions_archive",
            "role:decision_supersession_waivers",
            "scripts/decisions_md.py",
            "scripts/checks/decisions/**",
            *COMMON_GLOBS,
            *REGISTRY_GLOBS,
        ),
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_decision_currency",
        module="scripts.checks.decisions.validate_decision_currency",
        pre=True,
        pre_globs=(
            "role:decisions",
            "role:decisions_archive",
            "role:decisions_index",
            "docs/contracts/decision-entry.yaml",
            ".claude/skills/decision-scout/SKILL.md",
            "scripts/decisions_md.py",
            "scripts/checks/decisions/validate_decision_currency.py",
            *COMMON_GLOBS,
            *REGISTRY_GLOBS,
        ),
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_decision_reads_through_fixture",
        module="scripts.checks.decisions.decision_reads_through_fixture",
        pre=True,
        pre_globs=(
            "tests/*.py",
            "tests/**/*.py",
            "scripts/checks/decisions/decision_reads_through_fixture.py",
            *COMMON_GLOBS,
            *REGISTRY_GLOBS,
        ),
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_tier_b_membership",
        module="scripts.checks.decisions.validate_tier_b_membership",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_decision_id_patterns",
        module="scripts.checks.decisions.validate_tier_b_membership",
        pre=True,
        full_segment="full_after_lint",
    ),
    Entry(
        name="validate_shipped_decision_citations",
        module="scripts.checks.decisions.validate_shipped_decision_citations",
        # No pre_globs: any file a release ships may be in the diff.
        pre=True,
        full_segment="full_after_lint",
    ),
)
# timing trial, never merged
