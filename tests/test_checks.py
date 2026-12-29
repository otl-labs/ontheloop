"""The check engine, ontheloop.checks: what a check declares, and how checks are listed and found."""

from __future__ import annotations

import sys
import types
from collections.abc import Callable, Iterator

import pytest

from ontheloop import checks


def _nothing(failed: list[str]) -> None:
    return None


def _empty(failed: list[str]) -> None:
    checks.examined(0, unit="files")


def _some(failed: list[str]) -> None:
    checks.examined(3, unit="files")


def _unavailable(failed: list[str]) -> None:
    checks.skipped("no network")


def _fails(failed: list[str]) -> None:
    checks.examined(3, unit="files")
    checks.failure_detail(["a.py", "b.py"])
    failed.append("two files are wrong")


def _run(check: Callable[[list[str]], None]) -> tuple[checks.CheckOutcome, list[str] | None]:
    failed: list[str] = []
    with checks.outcome_scope("probe"):
        check(failed)
    detail = checks.pop_failure_detail()
    return checks.build_outcome("probe", "check", checks.pop_declaration(), bool(failed)), detail


@pytest.mark.parametrize(
    ("check", "status", "count", "unit", "reason"),
    [
        (_nothing, "undeclared", None, None, None),
        (_empty, "vacuous", 0, "files", None),
        (_some, "enforced", 3, "files", None),
        (_unavailable, "skipped", None, None, "no network"),
        (_fails, "failed", 3, "files", None),
    ],
)
def test_each_status_follows_from_what_the_check_did(check, status, count, unit, reason) -> None:
    outcome, _ = _run(check)
    assert outcome == checks.CheckOutcome("probe", "check", status, count, unit, reason)
    assert outcome.status in checks.STATUS_VOCABULARY


def test_failure_detail_reaches_its_own_run_and_never_the_next_one() -> None:
    assert _run(_fails)[1] == ["a.py", "b.py"]
    assert _run(_some)[1] is None


def test_a_declaration_made_before_the_scope_is_dropped() -> None:
    checks.examined(9)
    checks.failure_detail(["stale"])
    with checks.outcome_scope("scaffold", kind="scaffold"):
        pass
    assert checks.pop_declaration() is None
    assert checks.pop_failure_detail() is None


_MODULE = "probe_checks_module"
_ENTRIES = {"probe": checks.Entry("probe", _MODULE)}


@pytest.fixture
def probe_module(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
    monkeypatch.setattr(checks, "_registered", {})
    module = types.ModuleType(_MODULE)
    monkeypatch.setitem(sys.modules, _MODULE, module)
    module.probe = checks.register("probe")(lambda failed: failed.append("original"))  # type: ignore[attr-defined]
    yield module


def test_an_entry_reads_the_function_name_from_the_check_name() -> None:
    assert checks.Entry("probe", _MODULE).attr == "probe"
    assert checks.Entry("probe", _MODULE, attr="other").attr == "other"


def test_resolve_looks_the_function_up_on_every_call(probe_module: types.ModuleType) -> None:
    failed: list[str] = []
    checks.resolve(_ENTRIES, "probe")(failed)
    probe_module.probe = lambda failed: failed.append("patched")  # type: ignore[attr-defined]
    checks.resolve(_ENTRIES, "probe")(failed)
    assert failed == ["original", "patched"]


def test_an_unlisted_name_is_refused_by_name() -> None:
    with pytest.raises(checks.UnknownCheckError, match="no entry for check 'absent'"):
        checks.resolve(_ENTRIES, "absent")


def test_load_checks_returns_what_registered_itself(probe_module: types.ModuleType) -> None:
    loaded = checks.load_checks(_ENTRIES.values())
    assert loaded == {"probe": checks.Check("probe")}
    assert checks.get_check("probe") is loaded["probe"]
    loaded.clear()
    assert checks.get_check("probe") == checks.Check("probe")
