"""scripts/checks/_budget_assertion.py called directly: each verdict's exit code, notice, rec and manifest record."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from scripts.checks import _budget_assertion as ba
from scripts.checks.deps import affected_tests, module_cost_table, runner_speed, selection_budget

_FORCED = {"full_suite_forced": True}


@pytest.fixture()
def recs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, MagicMock]:
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setattr(runner_speed, "measure", lambda: None)
    monkeypatch.setattr(affected_tests, "write_manifest", MagicMock())
    monkeypatch.setattr(module_cost_table, "read_at_base_ref", lambda root: module_cost_table.CostTableRead("absent", {}, 0.0))
    made = {"breach": MagicMock(), "bypass": MagicMock()}
    monkeypatch.setattr(ba, "_file_budget_breach_rec", made["breach"])
    monkeypatch.setattr(ba, "_file_budget_bypass_rec", made["bypass"])
    return made


def _run(
    monkeypatch: pytest.MonkeyPatch, *, static: float = 10.0, test: float = 0.0, **fields: Any
) -> tuple[int, ba.BudgetRun]:
    monkeypatch.setattr(time, "monotonic", lambda: 1000.0 + static + test)
    values: dict[str, Any] = {
        "started_at": 1000.0,
        "diff_manifest": ["a.py"],
        "changed_tests": [],
        "manifest": {},
        "selection_fallback": False,
        "ignore_budget": False,
        "ignore_budget_reason": None,
        "phase_times": {"lint": static, "pytest_diff": test},
    }
    run = ba.BudgetRun(**(values | fields))
    try:
        ba.assert_budget(run)
    except SystemExit as exc:
        return int(exc.code or 0), run
    return 0, run


_BASE = selection_budget.TEST_BASE_SECONDS
_OVER = selection_budget.NON_TEST_BUDGET_SECONDS + 1


@pytest.mark.parametrize(
    ("fields", "outcome", "code", "rec", "notice"),
    [
        ({}, "within_budget", 0, None, None),
        ({"static": _OVER}, "non_test_breach", 1, None, "Fast-tier non-test budget breached"),
        ({"test": _BASE + 1, "ignore_budget": True}, "bypass", 0, "bypass", None),
        ({"test": _BASE + 1, "manifest": dict(_FORCED)}, "forced_waived", 0, None, "Fast-tier budget waived"),
        (
            {"test": ba._FORCED_FULL_SUITE_CEILING_SECONDS, "manifest": dict(_FORCED)},
            "forced_ceiling_breach",
            1,
            None,
            "Fast-tier forced-run ceiling breached",
        ),
        ({"test": _BASE + 1}, "breach", 1, "breach", None),
        (
            {"test": _BASE + 1, "changed_tests": [f"tests/t{i}.py" for i in range(100)]},
            "breadth_waived",
            0,
            None,
            "Fast-tier test budget waived",
        ),
    ],
)
def test_each_verdict_is_reported_recorded_and_exits(
    fields: dict[str, Any],
    outcome: str,
    code: int,
    rec: str | None,
    notice: str | None,
    recs: dict[str, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    exit_code, run = _run(monkeypatch, **fields)
    assert (exit_code, run.manifest["budget"]["outcome"]) == (code, outcome)
    assert {name for name, filer in recs.items() if filer.called} == ({rec} if rec else set())
    summary = tmp_path / "summary.md"
    assert (notice in summary.read_text(encoding="utf-8")) if notice else not summary.exists()


def test_a_degraded_selection_is_named_and_gets_no_breadth(
    recs: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wide = [f"tests/t{i}.py" for i in range(100)]
    code, run = _run(monkeypatch, test=_BASE + 1, changed_tests=wide, selection_fallback=True)
    assert (code, run.manifest["budget"]["outcome"]) == (1, "breach")
    assert "affected-set derivation fell back" in capsys.readouterr().out


def test_a_readable_cost_table_prices_the_run_and_a_failed_write_changes_nothing(
    recs: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(module_cost_table, "read_at_base_ref", lambda root: module_cost_table.CostTableRead("ok", {}, 0.0))
    monkeypatch.setattr(module_cost_table, "selection_cost", lambda selected, read, root: 1.0)
    monkeypatch.setattr(affected_tests, "write_manifest", MagicMock(side_effect=OSError("disk")))
    code, _ = _run(monkeypatch, test=_BASE - 1)
    out = capsys.readouterr().out
    assert code == 0 and "exceeds the recorded envelope" in out and "budget-block write failed -- loud skip" in out


_RERUN = "gh api -X POST repos/acme/app/actions/runs/77/rerun-failed-jobs"


@pytest.mark.parametrize(
    ("parse_ms", "non_test", "attempt", "said", "unsaid"),
    [
        (11.0, 300.0, "1", [_RERUN, "1.25 times slower", "about 240s", "not a flaky check"], ["Fix the named component"]),
        (11.0, 300.0, "2", ["already attempt 2", "Fix the named component"], [_RERUN]),
        (11.0, 300.0, None, ["Fix the named component"], [_RERUN, "SLOW MACHINE"]),
        (11.0, 340.0, "1", ["Fix the named component"], [_RERUN, "SLOW MACHINE"]),
        (10.56, 300.0, "1", ["Fix the named component"], [_RERUN, "SLOW MACHINE"]),
        (None, 300.0, "1", ["Fix the named component"], [_RERUN, "SLOW MACHINE"]),
        (8.8, 300.0, "2", ["Fix the named component"], ["do not re-run", "SLOW MACHINE"]),
    ],
    ids=[
        "slow-first-attempt",
        "slow-second-attempt",
        "not-on-github",
        "too-slow-anywhere",
        "at-the-line",
        "no-reading",
        "usual-second-attempt",
    ],
)
def test_only_a_slow_machines_first_failure_asks_for_one_re_run(
    parse_ms: float | None,
    non_test: float,
    attempt: str | None,
    said: list[str],
    unsaid: list[str],
    recs: dict[str, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    reading = None if parse_ms is None else {"version": runner_speed.VERSION, "parse_ms": [parse_ms + 4, parse_ms]}
    monkeypatch.setattr(runner_speed, "measure", lambda: reading)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/app")
    monkeypatch.setenv("GITHUB_RUN_ID", "77")
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT", raising=False)
    if attempt is not None:
        monkeypatch.setenv("GITHUB_RUN_ATTEMPT", attempt)

    code, run = _run(monkeypatch, static=non_test)

    budget = run.manifest["budget"]
    assert (code, budget["outcome"], budget["limit_s"]) == (1, "non_test_breach", selection_budget.NON_TEST_BUDGET_SECONDS)
    assert budget["runner_speed"] == reading
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert [text for text in said if text not in summary] == []
    assert [text for text in unsaid if text in summary] == []


@pytest.mark.parametrize("name", ["GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"])
@pytest.mark.parametrize("value", [None, "", "x y"])
def test_a_run_github_does_not_name_whole_never_gets_a_re_run_command(
    name: str, value: str | None, recs: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(runner_speed, "measure", lambda: {"version": runner_speed.VERSION, "parse_ms": [11.0]})
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/app")
    monkeypatch.setenv("GITHUB_RUN_ID", "77")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)

    assert _run(monkeypatch, static=300.0)[0] == 1

    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "Fix the named component" in summary and "gh api" not in summary and "SLOW MACHINE" not in summary


def test_a_slow_machine_changes_nothing_for_a_run_inside_the_budget(
    recs: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(runner_speed, "measure", lambda: {"version": runner_speed.VERSION, "parse_ms": [20.0]})
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    assert _run(monkeypatch, static=selection_budget.NON_TEST_BUDGET_SECONDS)[0] == 0
    assert "SLOW MACHINE" not in capsys.readouterr().out
