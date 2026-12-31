"""Shipped code opens the release's copy of a contract that ships, never the active project's file of that name (rec-7884)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from scripts.checks.ops_governance.validate_rec_relevance_contract import validate_rec_relevance_contract
from scripts.ci_rca import filing_tool
from scripts.ops_portal import cli, closure_gate, closure_verdict, rec_write_guidance
from scripts.paths import CONTRACTS_REL, use_project
from scripts.roadmap import plan_decision_drafts, plan_obligations
from tests.fixtures.portal_project import PORTAL_TARGETS, copy_from_checkout
from tests.fixtures.project_root import make_fixture_project

_CONTRACTS = (
    "ops_recommendations.yaml",
    "recommendation-relevance.yaml",
    "decision-entry.yaml",
    "decision-kind.yaml",
    "plan-obligations.yaml",
)


def _relevance() -> list[str]:
    failed: list[str] = []
    validate_rec_relevance_contract(failed)
    return failed


_READERS: dict[str, Callable[[], object]] = {
    "ci_rca/filing_tool": filing_tool.input_schema,
    "ops_portal/cli": lambda: [action.choices for action in cli._build_parser()._actions],
    "ops_portal/closure_gate": closure_gate.bound_statuses,
    "ops_portal/closure_verdict": closure_verdict.close_verdicts,
    "ops_portal/rec_write_guidance": rec_write_guidance.get_rec_write_guidance,
    "roadmap/plan_decision_drafts": lambda: [plan_decision_drafts._read_yaml(n) for n in _CONTRACTS[2:4]],
    "roadmap/plan_decision_drafts._size_findings": lambda: plan_decision_drafts._size_findings("## Decision {{N}}: X\n", None),
    "roadmap/plan_obligations": lambda: plan_obligations._rows_in_contract(plan_obligations._contract_path()),
    "ops_governance/validate_rec_relevance_contract": _relevance,
}


@pytest.mark.parametrize("reader", _READERS)
def test_shipped_readers_open_the_releases_contract(reader: str, tmp_path: Path) -> None:
    here = _READERS[reader]()
    project = make_fixture_project(tmp_path)
    copy_from_checkout(project, *PORTAL_TARGETS)
    contracts = project / CONTRACTS_REL
    for name in _CONTRACTS:
        (contracts / name).write_text("registration_surfaces: {}\n", encoding="utf-8")
    with use_project(project):
        assert _READERS[reader]() == here
    assert here or reader in ("roadmap/plan_obligations", "ops_governance/validate_rec_relevance_contract")
