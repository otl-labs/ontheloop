"""The growth warning: like is compared with like, one machine never decides, and one rec stands per episode (rec-8000)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from unittest.mock import MagicMock

import pytest

from scripts.checks.deps import runner_speed, selection_budget
from scripts.convergence_health import non_test_growth as growth
from scripts.convergence_health.budget_ingest import ingest_budget_breaches

from .budget_ingest.conftest import _archive, _artifact, _caller_for

_load_levels = growth.load_levels
_NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
_PLAN = ["docs/plans/PLAN-x.yaml"]
_PLANS, _OTHER = 100.0, 150.0
_LEVEL = {"dated": "2027-01-01", "phases": {"validate_cc_limits": 12.0}}
_LEVELS = {
    "line": 1.15,
    "machine_line": 1.2,
    "rec_tags": ["ws-owner"],
    "kinds": {
        "plans": {**_LEVEL, "what": "changes to plans only", "median_s": _PLANS, "min_runs": 40},
        "code": {**_LEVEL, "what": "all other changes", "median_s": _OTHER, "min_runs": 15},
    },
}
_CODE = ["docs/plans/PLAN-x.yaml", "scripts/validate.py"]


@pytest.fixture(autouse=True)
def _recorded_levels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(growth, "load_levels", lambda: _LEVELS)


def _block(files: list[str], seconds: float, slow: float = 1.0, **over: Any) -> dict[str, Any]:
    spent = seconds * slow
    block = {
        "outcome": "within_budget",
        "elapsed_s": spent + 60.0,
        "test_s": 50.0,
        "escalation_s": 10.0,
        "limit_s": 300.0,
        "dominant_phase": "validate_cc_limits",
        "phase_times": {"validate_cc_limits": 40.0 * slow, "pytest_diff": 50.0, "not a check": 9.0},
        "diff_manifest": files,
        "diff_file_count": len(files),
        "runner_speed": {"version": runner_speed.VERSION, "parse_ms": [99.0, runner_speed.USUAL_PARSE_MS * slow]},
    }
    return {**block, **over}


def _page(plans: float, code: float, n_plans: int = 75, n_code: int = 25, slow: float = 1.0) -> list[dict[str, Any]]:
    return [_block(_PLAN, plans, slow)] * n_plans + [_block(_CODE, code, slow)] * n_code


def _ingest(
    blocks: list[dict[str, Any]], recs: Optional[list[dict[str, Any]]] = None, at: datetime = _NOW, **kwargs: Any
) -> tuple[dict[str, Any], MagicMock]:
    artifacts = [{**_artifact(i + 1), "created_at": at.isoformat()} for i in range(len(blocks))]
    archives = {i + 1: _archive({"budget": block}) for i, block in enumerate(blocks)}
    portal = MagicMock(return_value="rec-9000")
    result = ingest_budget_breaches(
        gh_caller=_caller_for(artifacts),
        artifact_fetcher=lambda url: archives[int(url.split("/")[-2])],
        portal_caller=portal,
        open_recs=[r for r in recs or [] if r["status"] == "open"],
        resolved_recs=[r for r in recs or [] if r["status"] != "open"],
        owner="o",
        repo="r",
        **kwargs,
    )
    return result["growth"], portal


def _filed(status: str, written: datetime) -> dict[str, Any]:
    fields = growth.rec_fields(["x"])
    return {**fields, "id": "rec-8999", "status": status, "last_updated_timestamp": written.isoformat()}


def test_a_risen_speed_adjusted_median_files_one_rec() -> None:
    action, portal = _ingest(_page(_PLANS * 1.2, _OTHER))

    assert action == {"action": "file", "rec_id": "rec-9000", "judged": {"plans": 75, "code": 25}}
    ((verb, fields), _) = portal.call_args
    assert verb == "file" and fields["source"] == "budget_breach" and fields["tags"] == ["ws-owner"]
    assert "changes to plans only take 120 s at usual speed, 20% more than the 100 s" in fields["context"]
    assert "validate_cc_limits 40 s (was 12)" in fields["context"]
    assert "all other changes" not in fields["context"] and "not a check" not in fields["context"]


@pytest.mark.parametrize(
    "blocks",
    [
        _page(_PLANS * 1.14, _OTHER * 1.14),
        _page(_PLANS, _OTHER, slow=1.19),
        _page(_PLANS, _OTHER, n_plans=10, n_code=90),
        _page(_PLANS * 2, _OTHER, n_plans=39, n_code=61),
    ],
    ids=["under-the-line", "slow-machines", "a-week-of-code", "too-few-of-the-grown-kind"],
)
def test_nothing_is_said_when_the_checks_did_not_grow(blocks: list[dict[str, Any]]) -> None:
    action, portal = _ingest(blocks)
    assert action["action"] == "none" and not portal.called


def test_too_few_runs_to_judge_is_not_reported_as_no_growth() -> None:
    action, portal = _ingest(_page(_PLANS * 2, _OTHER * 2, n_plans=39, n_code=14))
    assert action == {"action": "not_judged", "rec_id": None, "judged": {"plans": 39, "code": 14}} and not portal.called


def test_a_page_without_one_usable_reading_is_loud() -> None:
    blocks = [_block(_PLAN, _PLANS, runner_speed=None)] * 40
    with pytest.raises(RuntimeError, match="none of the 40 runs"):
        _ingest(blocks)
    assert _ingest(blocks[1:])[0]["action"] == "not_judged"


def test_growth_only_other_changes_pay_is_seen() -> None:
    _, portal = _ingest(_page(_PLANS, _OTHER * 1.2))
    context = portal.call_args.args[1]["context"]
    assert "all other changes take 180 s" in context and "changes to plans only take" not in context


@pytest.mark.parametrize("slow", [1.25, 0.8])
def test_a_changed_usual_machine_asks_for_a_new_speed_constant(slow: float) -> None:
    _, portal = _ingest(_page(_PLANS, _OTHER, slow=slow))
    assert "USUAL_PARSE_MS" in portal.call_args.args[1]["context"]


@pytest.mark.parametrize(
    ("age", "seconds", "expected"),
    [(timedelta(days=2), 1.3, "update"), (timedelta(hours=23), 1.3, "unchanged"), (timedelta(days=2), 1.0, "none")],
    ids=["still-slow", "written-today", "fixed"],
)
def test_an_open_rec_is_rewritten_daily_only_while_the_checks_are_slow(age: timedelta, seconds: float, expected: str) -> None:
    now = datetime.now(timezone.utc)
    action, portal = _ingest(_page(_PLANS * seconds, _OTHER), [_filed("open", now - age)], at=now)
    assert action["action"] == expected and portal.called is (expected == "update")
    if portal.called:
        verb, fields = portal.call_args.args
        assert verb == "update" and set(fields) == {"id", "title", "context"} and "30% more" in fields["context"]


def test_an_open_rec_is_not_rewritten_for_runs_it_already_covers() -> None:
    action, portal = _ingest(_page(_PLANS * 1.3, _OTHER), [_filed("open", _NOW)], at=_NOW - timedelta(hours=1))
    assert action["action"] == "unchanged" and not portal.called


@pytest.mark.parametrize(("after", "expected"), [(timedelta(hours=-1), "drop"), (timedelta(hours=1), "file")])
def test_after_a_resolved_rec_only_newer_runs_count(after: timedelta, expected: str) -> None:
    action, portal = _ingest(_page(_PLANS * 1.3, _OTHER), [_filed("closed", _NOW)], at=_NOW + after)
    assert action["action"] == expected and portal.called is (expected == "file")


def test_a_dry_run_files_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    action, portal = _ingest(_page(_PLANS * 1.2, _OTHER), dry_run=True)
    assert action["action"] == "would_file" and not portal.called
    assert "checks other than tests have grown" in capsys.readouterr().out


@pytest.mark.parametrize(
    "over",
    [
        {"elapsed_s": None},
        {"elapsed_s": float("nan")},
        {"elapsed_s": float("inf")},
        {"runner_speed": {"version": runner_speed.VERSION, "parse_ms": [float("inf")]}},
        {"elapsed_s": 1.0},
        {"runner_speed": {"version": runner_speed.VERSION, "parse_ms": []}},
        {"runner_speed": {"version": runner_speed.VERSION, "parse_ms": ["x"]}},
        {"runner_speed": "fast"},
        {"phase_times": [1]},
    ],
)
def test_a_block_that_does_not_read_as_numbers_gives_no_sample(over: dict[str, Any]) -> None:
    assert growth.sample_from(_block(_PLAN, 100.0, **over), _artifact()) is None


def test_a_phase_time_that_is_not_finite_is_left_out() -> None:
    sample = growth.sample_from(
        _block(_PLAN, 100.0, phase_times={"validate_a": float("nan"), "validate_b": float("inf"), "validate_c": 2.0}),
        _artifact(),
    )
    assert sample is not None and sample.phases == {"validate_c": 2.0}


def test_a_cut_short_file_list_is_never_read_as_plans_only() -> None:
    sample = growth.sample_from(_block(_PLAN, 100.0, diff_file_count=21), _artifact())
    assert sample is not None and sample.kind == "code" and sample.seconds == pytest.approx(100.0)


def test_a_run_whose_time_does_not_read_is_not_newer() -> None:
    sample = growth.sample_from(_block(_PLAN, 100.0), {"created_at": "soon"})
    assert sample is not None and growth.newer_than([sample], _NOW) == []


def test_the_rec_passes_the_portals_own_checks() -> None:
    from scripts.ops_portal.acceptance_lint import lint_acceptance_command
    from scripts.ops_portal.risk_scoring import _derive_computed_fields
    from tests.fixtures.portal_gate import assert_portal_gate_clean

    fields = growth.rec_fields(["x"])
    assert lint_acceptance_command(fields["acceptance"]) == (True, None)
    _derive_computed_fields(fields)
    assert_portal_gate_clean("ops_recommendations", fields, insert=True)


def test_the_recorded_levels_read_and_leave_room_to_the_limit() -> None:
    levels = _load_levels()
    assert set(levels["kinds"]) == {"plans", "code"} and levels["rec_tags"]
    for level in levels["kinds"].values():
        assert set(level) == {"what", "dated", "median_s", "min_runs", "phases"}
        assert level["median_s"] * levels["line"] < selection_budget.NON_TEST_BUDGET_SECONDS
