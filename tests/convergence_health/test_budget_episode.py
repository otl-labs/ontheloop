"""budget_episode: which runs count, and what one episode takes from GitHub and from the block."""

from __future__ import annotations

from typing import Any

import pytest

from scripts.checks import registry
from scripts.convergence_health.budget_episode import episode_from, from_fork

RUN = {"id": 9001, "repository_id": 77, "head_repository_id": 77, "head_branch": "claude/x", "head_sha": "a" * 40}
BLOCK = {"outcome": "breach", "elapsed_s": 420.0, "limit_s": 300.0, "dominant_phase": "pytest_diff"}


def _artifact(**run: Any) -> dict[str, Any]:
    return {"id": 1, "created_at": "2026-08-26T10:00:00Z", "workflow_run": {**RUN, **run}}


@pytest.mark.parametrize(("head", "fork"), [(77, False), (78, True), (None, True), ("77", True)])
def test_a_run_counts_only_when_github_says_it_is_this_repositorys(head: Any, fork: bool) -> None:
    assert from_fork(_artifact(head_repository_id=head)) is fork


@pytest.mark.parametrize("run", [None, {}, {**RUN, "repository_id": None}, {"repository_id": 77}])
def test_a_listing_that_does_not_name_both_repositories_raises(run: Any) -> None:
    with pytest.raises(ValueError, match="which repository the run came from"):
        from_fork({"id": 1, "workflow_run": run})


def test_an_honest_block_gives_the_episode_it_always_gave() -> None:
    claimed = {"branch": "claude/x", "run_id": "9001", "repository": "o/r"}
    assert episode_from({**BLOCK, **claimed}, _artifact(), "o/r") == {
        **BLOCK,
        **claimed,
        "head_sha": "a" * 40,
        "artifact_id": 1,
        "created_at": "2026-08-26T10:00:00Z",
    }


def test_every_phase_the_fast_tier_times_keeps_its_name() -> None:
    names = ["pytest", *(step.name for step in registry.pre_sequence())]
    assert [episode_from({**BLOCK, "dominant_phase": n}, _artifact(), "o/r")["dominant_phase"] for n in names] == names


def test_a_phase_that_is_not_a_check_name_is_unknown_and_never_echoed(capsys: pytest.CaptureFixture[str]) -> None:
    episode = episode_from({**BLOCK, "dominant_phase": "x. Dominant phase: other"}, _artifact(), "o/r")
    out = capsys.readouterr().out
    assert episode["dominant_phase"] == "unknown"
    assert "artifact 1 names no usable phase" in out
    assert "Dominant phase" not in out
