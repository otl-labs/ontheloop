"""Mirror test for scripts/checks/verification/_plan_amendment_candidates.py (rec-6252)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

from scripts.checks.verification._plan_amendment_candidates import plan_step_candidates
from scripts.history_scrub import commit_map

_PLAN = "docs/plans/PLAN-x.yaml"
_REPO = Path(__file__).resolve().parents[3]


def _plan(*steps: dict) -> str:
    return yaml.safe_dump({"verification_plan": list(steps)})


def _run(base: str | None, head: str | None, status: str = "M", path: str = _PLAN) -> list[tuple[str, str, str]]:
    return plan_step_candidates([(status, path)], lambda _p: base, lambda _p: head)


class TestPlanStepCandidates:
    def test_deleted_step(self) -> None:
        assert _run(_plan({"step": 1}, {"step": 2}), _plan({"step": 1})) == [(_PLAN, "step-2", "deleted")]

    def test_deferred_after_merge(self) -> None:
        got = _run(_plan({"step": 7}), _plan({"step": 7, "after_merge": True}))
        assert got == [(_PLAN, "step-7", "deferred after merge")]

    def test_due_days_raised(self) -> None:
        base = _plan({"step": 3, "after_merge": True, "after_merge_due_days": 1})
        head = _plan({"step": 3, "after_merge": True, "after_merge_due_days": 3})
        assert _run(base, head) == [(_PLAN, "step-3", "due days 1 -> 3")]

    def test_due_days_removed_on_deferred_step(self) -> None:
        base = _plan({"step": 3, "after_merge": True, "after_merge_due_days": 1})
        head = _plan({"step": 3, "after_merge": True})
        assert _run(base, head) == [(_PLAN, "step-3", "due days 1 -> none")]

    def test_quoted_step_id_is_matched(self) -> None:
        got = _run(_plan({"step": "4"}), _plan({"step": 4, "after_merge": True}))
        assert got == [(_PLAN, "step-4", "deferred after merge")]

    def test_not_candidates(self) -> None:
        deferred = {"step": 5, "after_merge": True, "after_merge_due_days": 3}
        assert _run(_plan(deferred), _plan({**deferred, "after_merge_due_days": 1})) == []
        assert _run(_plan({"step": 5, "after_merge": True}), _plan({**deferred})) == []
        assert _run(_plan(deferred), _plan({**deferred, "after_merge_reason": "r"})) == []
        assert _run(_plan({"step": 1}), _plan({"step": 1}, {"step": 2, "after_merge": True})) == []
        assert _run(_plan({"step": 1}), _plan({"step": 1, "after_merge": False})) == []
        assert _run(_plan({"step": 1}), _plan({"step": 1}), status="A") == []
        assert _run(_plan({"step": 1}), None, status="D") == []
        assert _run(_plan({"step": 1}), _plan({"step": 1}), path="docs/other.yaml") == []

    def test_none_reads_and_stepless_plans_are_not_candidates(self) -> None:
        assert _run(None, _plan({"step": 1})) == []
        assert _run(_plan({"step": 1}), None) == []
        assert _run("slug: x\n", "slug: y\n") == []
        assert _run(_plan({"step": 1}, {"nostep": 1}), _plan({"step": 1})) == []

    def test_unparseable_fails_closed(self) -> None:
        good = _plan({"step": 1})
        expected = [(_PLAN, "plan", "unparseable")]
        assert _run("a: [", good) == expected
        assert _run(good, "- just\n- a list\n") == expected
        assert _run(yaml.safe_dump({"verification_plan": "nope"}), good) == expected
        assert _run(good, yaml.safe_dump({"verification_plan": [{"step": "x"}]})) == expected

    def test_pr_2912_real_diff_yields_steps_7_and_8_only(self) -> None:
        sha = commit_map.CommitMap(_REPO).new_for("303f195c")
        plan = "docs/plans/PLAN-staged-transcript-ingest.yaml"

        def show(ref: str) -> str | None:
            out = subprocess.run(
                ["git", "show", f"{ref}:{plan}"], cwd=_REPO, capture_output=True, text=True, encoding="utf-8", check=False
            )
            return out.stdout if out.returncode == 0 else None

        got = plan_step_candidates([("M", plan)], lambda _p: show(f"{sha}^"), lambda _p: show(sha))
        assert [node for _p, node, _d in got] == ["step-7", "step-8"]
