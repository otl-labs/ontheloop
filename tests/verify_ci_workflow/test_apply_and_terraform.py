"""Tests for scripts/verify_ci_workflow -- the apply-rca-fallback guard, the terraform-apply-concurrency guard and the
recovery-workflow-topology guard, each on the real files and on one broken copy per assertion.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import pytest

from scripts.verify_ci_workflow import (
    _check_apply_rca_fallback,
    _check_recovery_workflow_topology,
    _check_terraform_apply_concurrency,
    _load,
)

SANDBOX = ".github/workflows/terraform-apply-sandbox.yml"
RECONCILE = ".github/workflows/reconcile.yml"
Break = Callable[[dict[str, Any]], Any]


def _with(sandbox: dict[str, Any] | None = None, reconcile: dict[str, Any] | None = None) -> Any:
    real = {SANDBOX: _load(SANDBOX), RECONCILE: _load(RECONCILE)}
    return patch(
        "scripts.verify_ci_workflow._apply._load",
        side_effect=lambda path: (reconcile if "reconcile" in path else sandbox) or real[path],
    )


def _broken(path: str, mutate: Break) -> dict[str, Any]:
    data = copy.deepcopy(_load(path))
    mutate(data)
    return data


def _rerun_step(data: dict[str, Any]) -> dict[str, Any]:
    return next(s for s in data["jobs"]["gated-apply"]["steps"] if "gh workflow run ci-rca.yml" in str(s.get("run", "")))


def test_the_real_workflows_pass_all_three_guards() -> None:
    _check_apply_rca_fallback()
    _check_terraform_apply_concurrency()
    _check_recovery_workflow_topology()


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["jobs"].pop("gated-apply"), "not found"),
        (lambda d: d["jobs"]["gated-apply"]["permissions"].pop("actions"), "is missing 'actions: write'"),
        (lambda d: d["jobs"]["gated-apply"]["steps"].remove(_rerun_step(d)), "gated-apply is missing"),
        (lambda d: _rerun_step(d).update({"if": "${{ failure() }}"}), "gated-apply is missing"),
        (lambda d: _rerun_step(d).update({"run": "true"}), "gated-apply is missing"),
    ],
)
def test_apply_rca_fallback_refuses(mutate: Break, message: str) -> None:
    with _with(sandbox=_broken(SANDBOX, mutate)), pytest.raises(AssertionError, match=message):
        _check_apply_rca_fallback()


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["concurrency"].update({"group": "terraform-apply-sandbox"}), "not event-keyed"),
        (
            lambda d: d["concurrency"].update(
                {"group": "${{ github.event_name == 'pull_request' && 'a' || 'terraform-apply-sandbox' }}"}
            ),
            "per-PR format key",
        ),
        (
            lambda d: d["concurrency"].update(
                {"group": d["concurrency"]["group"].replace("'terraform-apply-sandbox'", "'other'")}
            ),
            "shared push/dispatch key",
        ),
        (lambda d: d["concurrency"].update({"cancel-in-progress": True}), "cancel-in-progress is not false"),
        (
            lambda d: d["concurrency"].update({"cancel-in-progress": "${{ github.event_name == 'pull_request' }}"}),
            "cancel-in-progress is not false",
        ),
        (lambda d: d["concurrency"].pop("queue"), "queue is not max"),
        (lambda d: d["concurrency"].update({"queue": 1}), "queue is not max"),
    ],
)
def test_apply_concurrency_refuses(mutate: Break, message: str) -> None:
    with _with(sandbox=_broken(SANDBOX, mutate)), pytest.raises(AssertionError, match=message):
        _check_terraform_apply_concurrency()


def test_reconcile_may_not_hold_the_apply_group() -> None:
    held = _broken(RECONCILE, lambda d: d["concurrency"].update({"group": "terraform-apply-sandbox"}))
    with _with(reconcile=held), pytest.raises(AssertionError, match="holds the apply group"):
        _check_terraform_apply_concurrency()


def _heal(data: dict[str, Any]) -> dict[str, Any]:
    return next(s for s in data["jobs"]["resolve-target"]["steps"] if s.get("id") == "heal")


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["jobs"].update({"apply-reconcile": {"steps": []}}), "not resolve-target alone"),
        (lambda d: d["jobs"]["resolve-target"].update({"environment": "tf-gated-apply"}), "names an Environment"),
        (lambda d: d["jobs"]["resolve-target"]["steps"].append({"run": "terraform apply plan.bin"}), "runs terraform"),
        (lambda d: d["jobs"]["resolve-target"]["steps"].remove(_heal(d)), "no single heal step"),
        (lambda d: _heal(d).pop("if"), "not gated on an actionable record"),
        (lambda d: _heal(d).update({"env": {"RED": "${{ github.event.inputs.rec_id }}"}}), "red commit the record gave"),
        (lambda d: _heal(d).update({"run": "echo done"}), "acknowledge-and-retry dispatch"),
    ],
)
def test_recovery_workflow_topology_refuses(mutate: Break, message: str) -> None:
    with _with(reconcile=_broken(RECONCILE, mutate)), pytest.raises(AssertionError, match=message):
        _check_recovery_workflow_topology()
