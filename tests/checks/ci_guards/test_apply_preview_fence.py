"""The fence around the apply workflow's preview job: predicates (a) and (j), each refused spelling in its own row."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.ci_guards import _trusted_plan_role_partition as part
from scripts.checks.ci_guards import validate_trusted_plan_environment as fence

ROOT = Path(__file__).resolve().parents[3]
Break = Callable[[dict[str, Any]], Any]


def _real() -> dict[str, Any]:
    return yaml.safe_load((ROOT / ".github/workflows" / part.APPLY_WORKFLOW).read_text(encoding="utf-8"))


def _preview(workflow: dict[str, Any]) -> dict[str, Any]:
    return workflow["jobs"][part.PREVIEW_JOB]


def _condition(workflow: dict[str, Any], old: str, new: str) -> None:
    job = _preview(workflow)
    assert old in job["if"]
    job["if"] = job["if"].replace(old, new)


def test_the_real_apply_workflow_passes_both_predicates() -> None:
    workflows = {part.APPLY_WORKFLOW: _real()}
    assert fence.check_environment_references(workflows) == []
    assert part.APPLY_WORKFLOW in fence.ENV_WORKFLOWS
    assert [jid for jid, _ in fence._governed(part.APPLY_WORKFLOW, _real())] == [part.PREVIEW_JOB]


ENVIRONMENT_SPELLINGS: list[tuple[str, Break]] = [
    ("another job in the Environment", lambda w: w["jobs"]["advisory-status"].update({"environment": fence.ENV})),
    (
        "another job in the mapping form",
        lambda w: w["jobs"]["gated-apply"].update({"environment": {"name": fence.ENV, "deployment": False}}),
    ),
    ("an expression for the name", lambda w: _preview(w).update({"environment": {"name": "${{ vars.PLAN_ENV }}"}})),
    ("no condition", lambda w: _preview(w).pop("if")),
    ("no pull request conjunct", lambda w: _condition(w, "github.event_name != 'pull_request' && ", "")),
    ("no main conjunct", lambda w: _condition(w, " && github.ref == 'refs/heads/main'", "")),
    ("another branch", lambda w: _condition(w, "refs/heads/main", "refs/heads/dev")),
    (
        "main as one choice of two",
        lambda w: _condition(w, "github.ref == 'refs/heads/main'", "(github.ref == 'refs/heads/main' || true)"),
    ),
    (
        "a disjunct that skips both",
        lambda w: _preview(w).update({"if": f"({_preview(w)['if']}) || github.event_name == 'push'"}),
    ),
    ("an always() disjunct", lambda w: _preview(w).update({"if": f"always() || ({_preview(w)['if']})"})),
]


@pytest.mark.parametrize(("what", "mutate"), ENVIRONMENT_SPELLINGS, ids=[what for what, _ in ENVIRONMENT_SPELLINGS])
def test_each_spelling_of_the_environment_rule_is_refused(what: str, mutate: Break) -> None:
    workflow = copy.deepcopy(_real())
    mutate(workflow)
    found = fence.check_environment_references({part.APPLY_WORKFLOW: workflow})
    assert found and all(line.startswith("a: ") for line in found), found


def test_the_mapping_form_without_deployment_false_is_refused() -> None:
    workflow = copy.deepcopy(_real())
    _preview(workflow)["environment"] = fence.ENV
    assert fence.check_deployment_false({part.APPLY_WORKFLOW: workflow})


def test_the_apply_workflow_may_not_be_called() -> None:
    workflow = copy.deepcopy(_real())
    workflow["on"] = {**workflow.pop(True), "workflow_call": {}}
    assert any("workflow_call" in line for line in fence.check_trusted_files({part.APPLY_WORKFLOW: workflow}))


def test_no_other_workflow_may_use_the_environment() -> None:
    other = {"jobs": {part.PREVIEW_JOB: copy.deepcopy(_preview(_real()))}}
    assert fence.check_environment_references({"reconcile.yml": other}) == [f"a: reconcile.yml:preview references {fence.ENV}"]
