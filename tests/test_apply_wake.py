"""Tests for scripts/ci/apply_wake.py -- the best-effort post-merge SHA->PR wake of the one job that applies."""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from scripts.ci.apply_wake import main, render_message

HEAD = "headsha"
SHA = "ackedsha"
HEAL = "start terraform-apply-sandbox.yml on main with acknowledge_red_commit set to the red commit"


def _env(**extra: str) -> dict[str, str]:
    return {"REPO": "o/r", "SHA": SHA, "HEAD_SHA": HEAD, "APPLY_OUTCOME": "success", **extra}


def _completed(stdout: str = "", returncode: int = 0) -> MagicMock:
    return MagicMock(stdout=stdout, returncode=returncode)


def test_green_names_the_commit_and_the_one_approval() -> None:
    message = render_message("gated-apply", "success", SHA, HEAD)
    assert f"converged GREEN for {HEAD}" in message and "after the operator's approval" in message
    assert HEAL not in message


@pytest.mark.parametrize("outcome", ["failure", "cancelled", "skipped", ""])
def test_anything_but_success_or_refused_is_red_and_names_the_heal(outcome: str) -> None:
    message = render_message("gated-apply", outcome, SHA, HEAD)
    assert f"did NOT converge (RED) for {HEAD}" in message and HEAL in message
    assert "asks for the one approval" in message


def test_gated_apply_refused_message_names_ack_retry() -> None:
    message = render_message("gated-apply", "refused", SHA, HEAD)
    assert "REFUSED the green convergence write" in message and "NOT overwritten" in message and HEAL in message
    assert "converged GREEN" not in message


def test_no_message_names_a_second_plan_or_a_second_approval() -> None:
    for outcome in ("success", "failure", "refused"):
        message = render_message("gated-apply", outcome, SHA, HEAD)
        assert "terraform-plan-trusted" not in message and "reconcile.yml" not in message and "reviewer" not in message


def test_pr_resolved_posts_comment() -> None:
    with (
        patch.dict(os.environ, _env(), clear=False),
        patch("subprocess.run", side_effect=[_completed("12\n"), _completed()]) as run,
    ):
        assert main(["--job", "gated-apply"]) == 0
    assert run.call_args_list[0].args[0][:3] == ["gh", "api", f"repos/o/r/commits/{SHA}/pulls"]
    comment = run.call_args_list[1].args[0]
    assert comment[:4] == ["gh", "pr", "comment", "12"]
    assert comment[-1] == render_message("gated-apply", "success", SHA, HEAD)


def test_no_pr_resolved_posts_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.dict(os.environ, _env(), clear=False), patch("subprocess.run", return_value=_completed("null\n")) as run:
        assert main(["--job", "gated-apply"]) == 0
    assert run.call_count == 1
    assert "No originating PR resolved" in capsys.readouterr().out


def test_gh_failure_exits_zero() -> None:
    with patch.dict(os.environ, _env(), clear=False), patch("subprocess.run", return_value=_completed("", 1)):
        assert main(["--job", "gated-apply"]) == 0


def test_gh_missing_exits_zero() -> None:
    with (
        patch.dict(os.environ, _env(), clear=False),
        patch("subprocess.run", side_effect=[_completed("5\n"), OSError("gone")]),
    ):
        assert main(["--job", "gated-apply"]) == 0
    with patch.dict(os.environ, _env(), clear=False), patch("subprocess.run", side_effect=OSError):
        assert main(["--job", "gated-apply"]) == 0


@pytest.mark.parametrize("argv", [[], ["--job", "nope"], ["--job", "apply-reconcile"], ["--job", "apply-sandbox"]])
def test_bad_usage_exits_two(argv: list[str]) -> None:
    assert main(argv) == 2
