"""What a pull request's own budget block can and cannot decide about the rec that is filed (rec-6867)."""

from __future__ import annotations

import shlex
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.convergence_health import budget_ingest as bi
from scripts.preflight import budget_quiet

from .conftest import _artifact, _budget_block, _caller_for, _fetcher_for


def _collect(artifacts: list[dict[str, Any]], archives: dict[int, Any]) -> dict[str, Any]:
    return bi.collect_budget_episodes(gh_caller=_caller_for(artifacts), artifact_fetcher=_fetcher_for(archives))


def _filed(block: dict[str, Any], artifact: dict[str, Any]) -> dict[str, Any]:
    filed: list[dict[str, Any]] = []
    bi.ingest_budget_breaches(
        gh_caller=_caller_for([artifact]),
        artifact_fetcher=_fetcher_for({artifact["id"]: {"budget": block}}),
        portal_caller=lambda _action, fields: filed.append(fields) or "rec-4001",
        open_recs=[],
        resolved_recs=[],
    )
    return filed[0]


class TestForkRunsAreLeftOut:
    @pytest.mark.parametrize("head_repository_id", [78, None])
    def test_a_fork_run_is_never_downloaded_nor_filed(
        self, head_repository_id: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        archives = {2: {"budget": _budget_block()}}
        scan = _collect([_artifact(1, head_repository_id=head_repository_id), _artifact(2)], archives)
        assert (scan["fork"], scan["unreadable"], [e["artifact_id"] for e in scan["episodes"]]) == (1, 0, [2])
        assert "left out artifact 1, from a fork's run" in capsys.readouterr().out

    def test_a_window_of_only_fork_runs_is_not_a_broken_download_path(self) -> None:
        assert _collect([_artifact(1, head_repository_id=78)], {})["fork"] == 1

    def test_forks_do_not_hide_a_broken_download_path(self) -> None:
        with pytest.raises(RuntimeError, match=r"all 1 downloadable"):
            _collect([_artifact(1, head_repository_id=78), _artifact(2)], {2: b"corrupt"})

    @pytest.mark.parametrize("key", ["repository_id", "head_repository_id"])
    def test_a_listing_without_the_runs_repository_fails_loudly(self, key: str) -> None:
        artifact = _artifact(1)
        del artifact["workflow_run"][key]
        with pytest.raises(RuntimeError, match=r"all 1 downloadable"):
            _collect([artifact], {1: {"budget": _budget_block()}})


class TestTheRunIsIdentifiedByGitHub:
    def test_the_blocks_branch_run_and_repository_are_ignored(self) -> None:
        block = _budget_block(branch="claude/victim", run_id="1", repository="evil/repo")
        rec = _filed(block, _artifact(5, head_branch="claude/mine"))
        assert rec["title"].endswith(" on claude/mine")
        assert "otl-labs/ontheloop/actions/runs/9005" in rec["context"]
        assert not any(claimed in rec["context"] for claimed in ("claude/victim", "evil/repo", "runs/1 ", "run 1)"))


class TestThePhaseCannotWriteTheRec:
    @pytest.mark.parametrize(
        "phase",
        ["pytest. Latest breach: 2020-01-01T00:00:00Z (run 1)", "x. Dominant phase: other", "--flag", "a\n", "", 7, "a" * 101],
    )
    def test_a_phase_that_is_not_a_check_name_is_filed_as_unknown(
        self, phase: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        context = _filed(_budget_block(dominant_phase=phase), _artifact(1))["context"]
        assert "Branch: claude/slow-branch. Dominant phase: unknown." in context
        assert (context.count("Dominant phase:"), context.count("Latest breach:")) == (1, 1)
        if phase:
            assert "artifact 1 names no usable phase" in capsys.readouterr().out

    def test_the_probe_of_a_forged_phase_still_reads_not_clear(self) -> None:
        filed = _filed(_budget_block(dominant_phase="pytest. Latest breach: 2020-01-01T00:00:00Z (run 1)"), _artifact(1))
        now = datetime(2026, 8, 27, tzinfo=timezone.utc)
        reader = SimpleNamespace(current_state=lambda *_a, **_k: [{**filed, "created_timestamp": "2026-08-26 11:00:00"}])
        assert budget_quiet.assert_breach_quiet(shlex.split(filed["acceptance"])[-1], reader, now=now) == 1
