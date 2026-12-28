"""The pull request DuckLake artifact build runs under the pull request CI role (rec-6599, Decision 238 cl.6)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
GITHUB_DIR = ROOT / ".github"
APPLY = GITHUB_DIR / "workflows" / "terraform-apply-sandbox.yml"
PR_ROLE = "agent-platform-github-ci-pr"
PLANNER_ROLE = "agent-platform-github-ci-planner"


def _load() -> dict[str, Any]:
    return yaml.safe_load(APPLY.read_text(encoding="utf-8"))


def _steps(wf: dict[str, Any]) -> list[dict[str, Any]]:
    return wf["jobs"]["ducklake-artifacts"]["steps"]


def role_problems(wf: dict[str, Any]) -> list[str]:
    """Why the job is not one sign-in as the PR role whose outcome the warning names and the build waits for."""
    signins = [s for s in _steps(wf) if str(s.get("uses", "")).startswith("aws-actions/configure-aws-credentials@")]
    if len(signins) != 1:
        return [f"{len(signins)} sign-in steps, expected 1"]
    out = []
    role = str(signins[0]["with"]["role-to-assume"]).rsplit("role/", 1)[-1]
    if role != PR_ROLE:
        out.append(f"signs in as {role}")
    outcome = f"steps.{signins[0].get('id')}.outcome"
    warnings = [s for s in _steps(wf) if s.get("if") == f"{outcome} != 'success'"]
    if len(warnings) != 1 or f"could not assume {PR_ROLE}." not in warnings[0]["run"]:
        out.append("the failed sign-in warning does not name the role")
    builds = [s for s in _steps(wf) if str(s.get("uses", "")).endswith("/build-ducklake-artifacts")]
    if [(b["with"]["mode"], b.get("if")) for b in builds] != [("upload-only", f"success() && {outcome} == 'success'")]:
        out.append("the upload does not wait for the sign-in")
    return out


def test_artifact_job_assumes_the_pull_request_role() -> None:
    assert role_problems(_load()) == []


def _set_role(wf: dict[str, Any]) -> None:
    step = next(s for s in _steps(wf) if "role-to-assume" in s.get("with", {}))
    step["with"]["role-to-assume"] = step["with"]["role-to-assume"].replace(PR_ROLE, PLANNER_ROLE)


def _set_warning(wf: dict[str, Any]) -> None:
    step = next(s for s in _steps(wf) if "OIDC_ASSUME_FAILED" in str(s.get("run", "")))
    step["run"] = step["run"].replace(PR_ROLE, PLANNER_ROLE)


def _drop_build_gate(wf: dict[str, Any]) -> None:
    next(s for s in _steps(wf) if s.get("id") == "build_ducklake").pop("if")


def _add_signin(wf: dict[str, Any]) -> None:
    _steps(wf).append(copy.deepcopy(next(s for s in _steps(wf) if "role-to-assume" in s.get("with", {}))))


@pytest.mark.parametrize("mutate", [_set_role, _set_warning, _drop_build_gate, _add_signin])
def test_a_changed_sign_in_is_red(mutate: Callable[[dict[str, Any]], None]) -> None:
    wf = _load()
    mutate(wf)
    assert role_problems(wf) != []


def test_only_the_drift_workflow_names_the_planner_role() -> None:
    users = {
        path.relative_to(GITHUB_DIR).as_posix()
        for path in GITHUB_DIR.rglob("*.y*ml")
        if f"role/{PLANNER_ROLE}" in path.read_text(encoding="utf-8")
    }
    assert users == {"workflows/terraform-drift.yml"}
