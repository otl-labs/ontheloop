"""budget_quiet probes: hermetic, reader and clock injected."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from scripts.preflight import alerts, budget_quiet

NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)


def _stamp(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _rec(phase: str = "pytest", created: float = 30, updated: float | None = 30) -> dict:
    return {
        "context": f"Branch: b. Dominant phase: {phase}.",
        "created_timestamp": _stamp(created),
        "last_updated_timestamp": None if updated is None else _stamp(updated),
    }


class Reader:
    def __init__(self, rows: Any = None, error: bool = False) -> None:
        self.rows, self.error = rows, error
        self.calls: list[tuple] = []

    def named(self, verb: str) -> Any:
        self.calls.append((verb,))
        if self.error:
            raise RuntimeError("down")
        return self.rows

    def current_state(self, table: str, **kw: Any) -> Any:
        self.calls.append((table, kw))
        if self.error:
            raise RuntimeError("down")
        return self.rows


class TestAssertBypassQuiet:
    def test_two_in_seven_days_is_clear(self) -> None:
        assert budget_quiet.assert_bypass_quiet(Reader([{}, {}])) == 0

    def test_three_in_seven_days_is_not_clear(self) -> None:
        assert budget_quiet.assert_bypass_quiet(Reader([{}, {}, {}])) == 1

    @pytest.mark.parametrize("reader", [Reader(error=True), Reader(None)])
    def test_reader_error_is_unmeasurable(self, reader: Reader, capsys) -> None:
        assert budget_quiet.assert_bypass_quiet(reader) == 2
        assert "UNMEASURABLE" in capsys.readouterr().out

    def test_never_calls_the_alert_helper(self, monkeypatch) -> None:
        monkeypatch.setattr(alerts, "_check_budget_bypass_alert", lambda *a: pytest.fail("alert helper called"))
        reader = Reader([])
        assert budget_quiet.assert_bypass_quiet(reader) == 0
        assert reader.calls == [("budget_bypass_recent",)]

    def test_bypass_threshold_is_the_alert_constant(self, monkeypatch) -> None:
        monkeypatch.setattr(alerts, "BUDGET_BYPASS_ALERT_THRESHOLD", 2)
        assert budget_quiet.assert_bypass_quiet(Reader([{}, {}])) == 1
        assert alerts._check_budget_bypass_alert([]) is None


class TestAssertBreachQuiet:
    def _run(self, rows: list, phase: str = "pytest") -> int:
        return budget_quiet.assert_breach_quiet(phase, Reader(rows), now=NOW)

    def test_quiet_phase_is_clear(self) -> None:
        assert self._run([_rec(), _rec(updated=None)]) == 0

    def test_filed_within_seven_days_is_not_clear(self) -> None:
        assert self._run([_rec(created=1, updated=None)]) == 1

    def test_updated_within_seven_days_is_not_clear(self) -> None:
        assert self._run([_rec(updated=1)]) == 1

    def test_other_phase_is_ignored(self) -> None:
        assert self._run([_rec(), _rec(phase="mypy", created=1)]) == 0

    def test_reader_error_or_missing_phase_is_unmeasurable(self) -> None:
        assert budget_quiet.assert_breach_quiet("pytest", Reader(error=True), now=NOW) == 2
        assert budget_quiet.assert_breach_quiet("pytest", Reader(None), now=NOW) == 2
        assert self._run([_rec()], phase="") == 2
        assert self._run([_rec()], phase="typo") == 2
        assert self._run([{**_rec(), "created_timestamp": "garbage"}]) == 2
        assert self._run([{**_rec(), "created_timestamp": None, "last_updated_timestamp": None}]) == 2

    def test_breach_probe_reads_once(self) -> None:
        reader = Reader([_rec()])
        budget_quiet.assert_breach_quiet("pytest", reader, now=NOW)
        assert reader.calls == [("ops_recommendations", {"row_filter": "source = 'budget_breach'"})]

    def test_no_portal_import(self) -> None:
        tree = ast.parse(Path(budget_quiet.__file__).read_text(encoding="utf-8"))
        names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        assert not any("ops_data_portal" in n or "ops_portal" in n for n in names)


def test_main_routes_each_mode(monkeypatch) -> None:
    monkeypatch.setattr(budget_quiet, "assert_bypass_quiet", lambda: 0)
    monkeypatch.setattr(budget_quiet, "assert_breach_quiet", lambda phase: 1 if phase == "pytest" else 2)
    assert budget_quiet.main(["--assert-bypass-quiet"]) == 0
    assert budget_quiet.main(["--assert-breach-quiet", "pytest"]) == 1
    assert budget_quiet.main(["--assert-breach-quiet"]) == 2
