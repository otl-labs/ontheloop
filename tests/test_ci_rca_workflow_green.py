"""workflow_green probe: the GitHub caller is injected."""

from __future__ import annotations

from typing import Any

import pytest

from scripts.ci_rca import workflow_green


@pytest.fixture(autouse=True)
def _token(monkeypatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "dummy")


def _caller(conclusion: str | None, seen: list[str] | None = None) -> Any:
    def call(url: str) -> Any:
        if seen is not None:
            seen.append(url)
        return {"workflow_runs": [] if conclusion is None else [{"conclusion": conclusion}]}

    return call


class TestAssertWorkflowGreen:
    def test_success_is_clear(self) -> None:
        seen: list[str] = []
        assert workflow_green.assert_workflow_green(".github/workflows/ci.yml", _caller("success", seen)) == 0
        assert seen[0].endswith("/actions/workflows/ci.yml/runs?branch=main&status=completed&per_page=1")

    def test_failure_is_not_clear(self) -> None:
        assert workflow_green.assert_workflow_green("ci.yml", _caller("failure")) == 1

    def test_no_token_is_unmeasurable(self, monkeypatch) -> None:
        monkeypatch.delenv("GH_TOKEN")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        assert workflow_green.assert_workflow_green("ci.yml", _caller("success")) == 2

    def test_no_completed_run_is_unmeasurable(self) -> None:
        assert workflow_green.assert_workflow_green("ci.yml", _caller(None)) == 2

    def test_request_error_is_unmeasurable(self) -> None:
        def boom(url: str) -> Any:
            raise OSError("down")

        assert workflow_green.assert_workflow_green("ci.yml", boom) == 2


def test_main_passes_the_workflow(monkeypatch) -> None:
    monkeypatch.setattr(workflow_green, "assert_workflow_green", lambda wf: 0 if wf == "ci.yml" else 1)
    assert workflow_green.main(["--assert-workflow-green", "ci.yml"]) == 0
