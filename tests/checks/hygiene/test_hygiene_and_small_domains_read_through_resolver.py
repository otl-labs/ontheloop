"""The small check domains and the shared check helpers read through the path resolver (rec-6026).

Plan: PLAN-small-check-domains-onto-resolver. The two pins below quote the role tables' paths, so the data-edge channel
selects this file on every diff of either table.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import pkgutil
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

import scripts.checks
from scripts.checks import _marker_guard
from scripts.checks.hygiene import _repo_paths, validate_check_accounting
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.checks.prose import prose_budget_raises
from scripts.checks.sloc import validate_sloc_budget_raises as sloc_raises
from scripts.checks.structural import _byte_raises, budget_raises
from scripts.paths import contract_rel, role_rel

REPO = Path(__file__).resolve().parents[3]
PATH_ROLES = "packages/ontheloop-py/src/ontheloop/paths/roles.yaml"
OWN_ROLES = "ontheloop/paths/roles.yaml"
DOMAINS = tuple(f"scripts/checks/{d}/" for d in ("hygiene", "structural", "sloc", "prose", "typing"))


def _in_scope(module: str) -> bool:
    return module.startswith(DOMAINS) or Path(module).parent.as_posix() == "scripts/checks"


def test_small_check_domains_hold_zero_sites() -> None:
    sites = _repo_paths._all_sites(REPO)
    assert sites
    left = [(m, s.line, s.literal) for m, s, excused in sites if _in_scope(m) and s.gated and not excused]
    assert left == []
    modules = sorted((REPO / "scripts/checks/hygiene").glob("*.py"))
    assert modules
    for module in modules:
        assert root_sites(module.read_text(encoding="utf-8"))[0] == [], module.name


def test_resolved_names_are_byte_identical() -> None:
    assert {name: role_rel(name) for name in ("check_accounting_baseline", "prose_budgets", "sloc_budgets")} == {
        "check_accounting_baseline": "ontheloop/checks/accounting_baseline.yaml",
        "prose_budgets": "ontheloop/checks/prose_budgets.yaml",
        "sloc_budgets": "ontheloop/checks/sloc_budgets.yaml",
    }
    assert role_rel("structural_size_budgets") == "ontheloop/checks/structural_size_budgets.yaml"
    assert (role_rel("requirements_in"), role_rel("requirements_fast")) == ("requirements.in", "requirements-fast.txt")
    assert [contract_rel(f"{n}.yaml") for n in ("approval-routing", "check-accounting", "file-router")] == [
        "docs/contracts/approval-routing.yaml",
        "docs/contracts/check-accounting.yaml",
        "docs/contracts/file-router.yaml",
    ]
    specs = {
        sloc_raises._SPEC: "ontheloop/checks/sloc_budgets.yaml",
        prose_budget_raises._SPEC: "ontheloop/checks/prose_budgets.yaml",
        budget_raises._BUDGET_SPEC: "ontheloop/checks/structural_size_budgets.yaml",
        budget_raises._LONG_LINE_SPEC: "ontheloop/checks/structural_size_budgets.yaml",
        _byte_raises._DIFF_SPEC: "ontheloop/checks/structural_size_budgets.yaml",
        _byte_raises._STATE_SPEC: "ontheloop/checks/structural_size_budgets.yaml",
    }
    assert len(specs) == 6
    for spec, rel in specs.items():
        assert _marker_guard.registry_rel(spec) == rel


def test_every_live_spec_names_one_locator() -> None:
    found: dict[int, _marker_guard.RegistrySpec] = {}
    for info in pkgutil.walk_packages(scripts.checks.__path__, "scripts.checks."):
        for value in vars(importlib.import_module(info.name)).values():
            if isinstance(value, _marker_guard.RegistrySpec):
                found[id(value)] = value
    assert len(found) > 6
    for spec in found.values():
        assert sum(1 for locator in (spec.role, spec.contract, spec.rel_path) if locator) == 1, spec.label
        assert _marker_guard.registry_rel(spec), spec.label


def _role_table(name: str) -> str:
    return f"roots: {{project: project_root}}\nroles:\n  {name}: {{root: project, path: old/{name}.yaml, required: true}}\n"


def _accounting(failed: list[str], base_reader: Callable[[str], str | None]) -> None:
    with patch.object(_marker_guard, "default_base_reader", base_reader):
        validate_check_accounting.validate_check_accounting(failed)


def _byte_legs(failed: list[str], base_reader: Callable[[str], str | None]) -> None:
    failed.extend(
        _byte_raises.violations((REPO / "ontheloop/checks/structural_size_budgets.yaml").read_text("utf-8"), base_reader)
    )


@pytest.mark.parametrize(
    ("role", "head", "guard", "reads"),
    [
        ("sloc_budgets", "ontheloop/checks/sloc_budgets.yaml", sloc_raises.validate_sloc_budget_raises, True),
        ("prose_budgets", "ontheloop/checks/prose_budgets.yaml", prose_budget_raises.validate_prose_budget_raises, True),
        (
            "structural_size_budgets",
            "ontheloop/checks/structural_size_budgets.yaml",
            budget_raises.validate_structural_size_budget_raises,
            True,
        ),
        ("structural_size_budgets", "ontheloop/checks/structural_size_budgets.yaml", _byte_legs, False),
        ("check_accounting_baseline", "ontheloop/checks/accounting_baseline.yaml", _accounting, True),
    ],
    ids=["sloc", "prose", "structural", "byte", "accounting"],
)
def test_raise_guards_read_base_at_base_role_path(role: str, head: str, guard: Callable[..., None], reads: bool) -> None:
    text = (REPO / head).read_text(encoding="utf-8")
    asked: list[str] = []

    def reader(rel: str) -> str | None:
        asked.append(rel)
        if rel == PATH_ROLES:
            return _role_table(role)
        if rel == OWN_ROLES:
            return None
        return text if rel == f"old/{role}.yaml" else (REPO / rel).read_text(encoding="utf-8")

    failed: list[str] = []
    with contextlib.redirect_stdout(io.StringIO()):
        guard(failed, base_reader=reader)
    assert failed == []
    assert PATH_ROLES in asked and head not in asked
    assert (f"old/{role}.yaml" in asked) is reads
