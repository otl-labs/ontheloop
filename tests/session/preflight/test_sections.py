"""The sections that only one repository has (scripts/preflight/sections.py), driven through preflight's own main()."""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from scripts.preflight import _repository_sections, sections
from scripts.preflight.sections import Inputs, Section
from tests.fixtures.session_preflight_module import preflight as _preflight

_CHECKOUT = Path(__file__).resolve().parents[3]


def _run_main(
    convergence: tuple[bool | None, dict[str, Any] | None] = (None, None), **options: str
) -> tuple[int, dict[str, Any]]:
    """main() with credentials down and a good environment, so its exit code is decided by the sections."""
    with ExitStack() as stack:
        for target, value in {
            "scripts.preflight.env_git.check_venv": True,
            "scripts.preflight.env_git.get_git_status": ("claude/test", False, []),
            "scripts.preflight.env_git._get_recent_main_commits": [],
            "scripts.preflight.aws_infra.check_credentials": "unavailable",
            "scripts.preflight.convergence.check_terraform_pending": convergence,
        }.items():
            stack.enter_context(patch(target, return_value=value))
        code = _preflight.main(**options)
    return code, json.loads(_preflight.report_path().read_text(encoding="utf-8"))


def _install(monkeypatch: pytest.MonkeyPatch, *listed: Section) -> None:
    monkeypatch.setattr(_repository_sections, "SECTIONS", listed)


def _section(name: str, collect: Any, show: Any = lambda values: None) -> Section:
    return Section(name, ("own_signal",), collect, show)


def test_preflight_runs_without_the_repositorys_own_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sections, "REPOSITORY_SECTIONS", "scripts.preflight._no_such_module")
    code, report = _run_main()
    assert code == 0
    state = report["repository_sections"]
    assert (state["status"], state["reason"], state["sections"]) == ("not_installed", None, {})
    assert state["not_provided"] == list(sections.SECTION_KEYS) and not set(sections.SECTION_KEYS) & set(report)
    assert "dependabot_stranded_prs" in sections.SECTION_KEYS and "recent_main_commits" in report


def test_the_entry_loads_without_the_modules_behind_the_sections() -> None:
    code = (
        "import sys; sys.modules.update(dict.fromkeys(['scripts.preflight._repository_sections', "
        "'scripts.preflight.convergence', 'scripts.preflight.dependabot', 'scripts.preflight.roadmap_state', "
        "'scripts.roadmap.platform_roadmap'])); "
        "import scripts.session.preflight"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=_CHECKOUT, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr


def test_every_section_of_this_repository_is_there() -> None:
    with patch("scripts.roadmap.platform_roadmap.compute_state_dict", return_value={}):
        code, report = _run_main()
    assert code == 0
    state = report["repository_sections"]
    assert (state["status"], state["not_provided"]) == ("ok", [])
    assert state["sections"] == {section.name: {"status": "ok"} for section in _repository_sections.SECTIONS}
    assert {key for section in _repository_sections.SECTIONS for key in section.keys} == set(sections.SECTION_KEYS)


def test_only_a_key_that_no_section_has_is_named_as_not_provided(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sections, "SECTION_KEYS", ("own_signal", "nobodys_signal"))
    _install(monkeypatch, _section("first", lambda inputs: {}))
    _, report = _run_main()
    assert report["own_signal"] is None and "nobodys_signal" not in report
    assert report["repository_sections"]["not_provided"] == ["nobodys_signal"]


def test_a_provided_key_is_not_named_as_not_provided(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sections, "SECTION_KEYS", ("own_signal", "nobodys_signal"))
    _install(monkeypatch, _section("first", lambda inputs: {"own_signal": 1}))
    _, report = _run_main()
    assert report["own_signal"] == 1 and report["repository_sections"]["not_provided"] == ["nobodys_signal"]


def test_the_dependabot_section_reports_and_prints_the_backlog(capsys: pytest.CaptureFixture[str]) -> None:
    backlog = {"open_total": 1, "by_ecosystem": {"pip": 1}, "stranded": [{"number": 7}], "quota_saturated": []}
    with patch("scripts.preflight.dependabot.check_stranded_prs", return_value=backlog):
        _, report = _run_main()
    assert report["dependabot_stranded_prs"] == backlog
    assert "Dependabot backlog alert: 1 of 1" in capsys.readouterr().err


def test_the_roadmap_state_is_a_section() -> None:
    state = {
        "next_eligible": [{"id": "T1.1"}],
        "strategic_pending": [],
        "active_tier": "T1",
        "stale_cache_note": "not reported",
    }
    slim = {"next_eligible": [{"id": "T1.1"}], "strategic_pending": []}
    decisions = patch("scripts.preflight.recs_cache._get_latest_decision_ts", return_value="2027-01-01 00:00:00")
    with decisions, patch("scripts.roadmap.platform_roadmap.compute_state_dict", return_value=state) as compute:
        _, report = _run_main()
        _, full = _run_main(roadmap_detail="full")
    assert report["repository_sections"]["sections"]["roadmap"] == {"status": "ok"}
    assert report["platform_roadmap"] == slim
    assert full["platform_roadmap"].items() >= (slim | {"active_tier": "T1", "blocked": []}).items()
    assert {call.kwargs["latest_decision_ts"] for call in compute.call_args_list} == {"2027-01-01 00:00:00"}


def test_a_roadmap_that_cannot_be_read_is_never_an_empty_one() -> None:
    _, report = _run_main()  # the fixture project has no roadmap file
    assert report["platform_roadmap"] is None
    state = report["repository_sections"]["sections"]["roadmap"]
    assert state["status"] == "failed" and "the roadmap cannot be read" in state["reason"]


def test_the_convergence_record_is_a_section(capsys: pytest.CaptureFixture[str]) -> None:
    red = {
        "status": "red",
        "red_age_hours": 5.0,
        "red_since": "2027-01-01T00:00:00Z",
        "commit_sha": "abcdef0123",
        "run_url": "u",
    }
    dead = {"run_url": "u", "conclusion": "failure", "created_at": "2027-01-01T00:00:00Z"}
    signals = "scripts.preflight.ci_rca_signals._check_convergence"
    with (
        patch(f"{signals}_sensor_liveness", return_value=dead) as liveness,
        patch(f"{signals}_rca_gap", return_value=red) as gap,
    ):
        _, report = _run_main(convergence=(True, red))
    assert report["repository_sections"]["sections"]["convergence"] == {"status": "ok"}
    assert (report["terraform_pending"], report["convergence_health"]) == (True, red)
    assert (report["convergence_sensor_liveness_alert"], report["convergence_rca_gap_alert"]) == (dead, red)
    liveness.assert_called_once_with("unavailable")
    gap.assert_called_once_with(red, None)
    printed = capsys.readouterr().err
    assert "Convergence sensor liveness alert: latest convergence-health.yml run concluded 'failure'" in printed
    assert "Convergence RCA gap alert: record red 5.0h (commit abcdef01)" in printed


@pytest.mark.parametrize(
    ("module", "reason"),
    [
        (ModuleNotFoundError("No module named 'other'", name="other"), "ModuleNotFoundError: No module named 'other'"),
        (SimpleNamespace(), "AttributeError: 'types.SimpleNamespace' object has no attribute 'SECTIONS'"),
        (SimpleNamespace(SECTIONS=7), "TypeError: 'int' object is not iterable"),
    ],
)
def test_a_module_that_cannot_be_loaded_is_never_read_as_absent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], module: Any, reason: str
) -> None:
    def load(name: str) -> Any:
        if isinstance(module, Exception):
            raise module
        return module

    monkeypatch.setattr(sections, "importlib", SimpleNamespace(util=sections.importlib.util, import_module=load))
    code, report = _run_main()
    assert code == 1
    state = report["repository_sections"]
    assert (state["status"], state["reason"]) == ("failed", reason)
    assert state["not_provided"] == [] and "dependabot_stranded_prs" not in report
    assert f"CRITICAL: scripts.preflight._repository_sections cannot be used: {reason}" in capsys.readouterr().out


def test_a_failing_module_lookup_is_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A module object without a spec makes the real importlib.util.find_spec raise.
    monkeypatch.setitem(sys.modules, sections.REPOSITORY_SECTIONS, ModuleType(sections.REPOSITORY_SECTIONS))
    code, report = _run_main()
    reason = "ValueError: scripts.preflight._repository_sections.__spec__ is None"
    assert code == 1
    assert report["repository_sections"] == {"status": "failed", "reason": reason, "sections": {}, "not_provided": []}
    assert f"CRITICAL: scripts.preflight._repository_sections cannot be used: {reason}" in capsys.readouterr().out


def test_an_entry_that_is_no_section_is_reported_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        _repository_sections, "SECTIONS", (_section("first", lambda inputs: {"own_signal": 1}), ("second", ()))
    )
    code, report = _run_main()
    assert code == 1 and "own_signal" not in report
    state = report["repository_sections"]
    assert (state["status"], state["reason"]) == ("failed", "TypeError: SECTIONS holds entries that are no Section: ['tuple']")


def test_a_section_whose_lines_cannot_be_printed_is_a_failed_section(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def show(values: dict[str, Any]) -> None:
        raise KeyError("open_total")

    _install(monkeypatch, _section("first", lambda inputs: {"own_signal": 1}, show))
    code, report = _run_main()
    reason = "its lines cannot be printed: KeyError: 'open_total'"
    assert code == 0 and report["own_signal"] is None
    assert report["repository_sections"]["sections"] == {"first": {"status": "failed", "reason": reason}}
    assert f"Preflight section first FAILED, its report keys are null: {reason}" in capsys.readouterr().err


@pytest.mark.parametrize("returned", [{}, {"own_signal": 1, "other": 2}, ValueError("no answer")])
def test_a_failed_section_has_null_keys_and_a_named_reason(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], returned: Any
) -> None:
    def collect(inputs: Inputs) -> dict[str, Any]:
        if isinstance(returned, Exception):
            raise returned
        return returned

    _install(
        monkeypatch,
        _section("first", collect),
        Section("second", ("other_signal",), lambda inputs: {"other_signal": 3}, print),
    )
    _, report = _run_main()
    assert report["own_signal"] is None and report["other_signal"] == 3
    states = report["repository_sections"]["sections"]
    assert states["first"]["status"] == "failed" and states["second"] == {"status": "ok"}
    assert f"Preflight section first FAILED, its report keys are null: {states['first']['reason']}" in capsys.readouterr().err


def test_a_section_never_replaces_a_key_of_the_report(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, Section("grabs", ("recs_read_status",), lambda inputs: {"recs_read_status": "ok"}, print))
    code, report = _run_main()
    assert code == 1
    assert report["recs_read_status"] == "reader_unreachable"
    assert report["repository_sections"]["reason"] == "report keys declared twice: ['recs_read_status']"


def test_two_sections_never_share_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    twice = [_section(name, lambda inputs: {"own_signal": 1}) for name in ("first", "second")]
    _install(monkeypatch, *twice)
    code, report = _run_main()
    assert code == 1 and "own_signal" not in report


def test_a_section_never_claims_the_key_of_the_section_states(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, Section("grabs", (sections.REPORT_KEY,), lambda inputs: {sections.REPORT_KEY: 1}, print))
    code, report = _run_main()
    assert code == 1
    assert report[sections.REPORT_KEY]["reason"] == "report keys declared twice: ['repository_sections']"


def test_a_repeated_section_name_never_hides_a_failed_section(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(inputs: Inputs) -> dict[str, Any]:
        raise ValueError("no answer")

    fine = Section("same", ("other_signal",), lambda inputs: {"other_signal": 3}, print)
    _install(monkeypatch, _section("same", broken), fine)
    code, report = _run_main()
    assert code == 1
    assert report[sections.REPORT_KEY]["reason"] == "section names declared twice: ['same']"
