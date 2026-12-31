"""Acceptance test for rec-6259: this repository's baseline and budget lists are instance files, each beside a default."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks._marker_guard_state_options import base_role_rel
from scripts.checks.deps.affected_tests import derive_affected_tests
from scripts.checks.structural import _classify
from scripts.paths import contract_rel, role, role_rel, role_table

ROOT = Path(__file__).resolve().parents[3]
HOMES = {
    "check_accounting_baseline": "ontheloop/checks/accounting_baseline.yaml",
    "composite_action_body_baseline": "ontheloop/checks/composite_action_body_baseline.yaml",
    "coverage_baseline": "ontheloop/checks/coverage_baseline.yaml",
    "decision_census": "ontheloop/decisions/census.yaml",
    "decision_options_exemptions": "ontheloop/decisions/options_exemptions.yaml",
    "decision_supersession_waivers": "ontheloop/decisions/supersession_waivers.yaml",
    "fidelity_baseline": "ontheloop/decisions/fidelity_baseline.yaml",
    "mypy_baseline": "ontheloop/checks/mypy_baseline.yaml",
    "orphan_baseline": "ontheloop/decisions/orphan_baseline.yaml",
    "prose_budgets": "ontheloop/checks/prose_budgets.yaml",
    "roadmap_liveness_baseline": "ontheloop/roadmap/liveness_baseline.yaml",
    "sloc_budgets": "ontheloop/checks/sloc_budgets.yaml",
    "structural_size_budgets": "ontheloop/checks/structural_size_budgets.yaml",
}


@pytest.mark.parametrize("name", sorted(HOMES))
def test_list_is_an_instance_file(name: str) -> None:
    assert role_table()[name].root == "instance"
    assert role_rel(name) == HOMES[name]
    assert (ROOT / HOMES[name]).is_file()
    assert list((ROOT / "config").rglob(f"{name}.yaml")) == []


def test_class_table_and_rosters_are_two_files_and_one_registry() -> None:
    assert role_table()["structural_size_classes"].root == "release"
    classes = yaml.safe_load(role("structural_size_classes").read_text(encoding="utf-8"))
    rosters = yaml.safe_load((ROOT / HOMES["structural_size_budgets"]).read_text(encoding="utf-8"))
    assert set(rosters) == {"schema_version"} | _classify._ROSTER_KEYS
    assert not _classify._ROSTER_KEYS & set(classes)
    assert [row["slug"] for row in classes["classes"] if "defer_to_incumbent" in row] == []
    deferred = rosters.pop("defer_to_incumbent")
    table = {row["slug"]: row for row in classes["classes"]}
    registry = _classify.load_registry()
    assert {key: registry[key] for key in rosters} == rosters
    assert {row["slug"]: row for row in registry["classes"]} == {
        slug: {**row, **({"defer_to_incumbent": deferred[slug]} if slug in deferred else {})} for slug, row in table.items()
    }


def test_the_file_router_sends_a_size_question_to_both_files() -> None:
    routes = yaml.safe_load((ROOT / contract_rel("file-router.yaml")).read_text(encoding="utf-8"))["routes"]
    (row,) = [row for row in routes if row["topic"] == "structural-size-budgets"]
    assert row["targets"] == [role_table()["structural_size_classes"].path, HOMES["structural_size_budgets"]]


@pytest.mark.parametrize("name", sorted(HOMES))
def test_base_read_follows_an_instance_row(name: str) -> None:
    row = f"  {name}: {{root: instance, path: old/x.yaml, required: true}}\n"
    table = f"roots: {{project: project_root, instance: instance_root}}\nroles:\n{row}"
    reader = {"packages/ontheloop-py/src/ontheloop/paths/roles.yaml": table}.get
    assert base_role_rel(name, reader) == "ontheloop/old/x.yaml"


def test_a_change_to_a_size_list_runs_the_tests_that_read_it() -> None:
    headroom = {
        "tests/checks/contracts/test_release_classification_headroom.py",
        "tests/checks/contracts/test_telemetry_observations_headroom.py",
        "tests/checks/contracts/test_verification_registry_headroom.py",
    }
    classes = role("structural_size_classes").relative_to(ROOT).as_posix()

    def picked(rel: str) -> set[str]:
        return set(derive_affected_tests([("M", rel)], repo_root=ROOT)["selected"])

    readers = {
        "tests/checks/contracts/test__structural_assumptions.py",
        "tests/checks/hygiene/test_hygiene_and_small_domains_read_through_resolver.py",
    }
    assert headroom | readers <= picked(HOMES["structural_size_budgets"])
    assert headroom | {"tests/checks/contracts/test_ratchet_rule_once.py"} <= picked(classes)
