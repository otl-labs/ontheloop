"""Integration of run_precommit_checks with the targeted baseline scan (rec-5768, rec-4124, rec-4128)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.checks import _common
from scripts.checks._scaffolding import run_precommit_checks
from scripts.checks.deps import selection_budget
from tests.fixtures.subprocess_stubs import _mock_completed

_CONFIG = "repos:\n- repo: r\n  hooks:\n  - id: detect-secrets\n    args: ['--baseline', '.secrets.baseline']\n"


def _bl(results: dict, plugins: str = "A", gen: str = "t0") -> str:
    return json.dumps(
        {"version": "1", "plugins_used": [{"name": plugins}], "filters_used": [], "results": results, "generated_at": gen}
    )


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base: str, head: str, files: list[str], capsys):
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    (tmp_path / ".secrets.baseline").write_text(head, encoding="utf-8")
    with patch("scripts.checks._common.run") as mock_run:
        mock_run.side_effect = [_mock_completed(0, stdout=_CONFIG), _mock_completed(0, stdout=base), _mock_completed(0)]
        escalated = run_precommit_checks([], all_files=False, files=files)
    return escalated, mock_run.call_args.args[0], capsys.readouterr().out


class TestLineOnlyBaselineChangeDoesNotEscalate:
    def test_hook_runs_over_the_diff_only(self, tmp_path, monkeypatch, capsys) -> None:
        base = _bl({"a.py": [{"type": "t", "line_number": 1}]})
        head = _bl({"a.py": [{"type": "t", "line_number": 2}]}, gen="t1")
        escalated, cmd, _out = _run(tmp_path, monkeypatch, base, head, [".secrets.baseline", "a.py"], capsys)
        assert escalated is False
        assert "--all-files" not in cmd
        assert cmd[cmd.index("--files") + 1 :] == [".secrets.baseline", "a.py"]


class TestTargetedRunIsNotEscalated:
    def test_entry_change_outside_diff_adds_that_file(self, tmp_path, monkeypatch, capsys) -> None:
        (tmp_path / "b.py").write_text("x", encoding="utf-8")
        base = _bl({"b.py": [{"type": "t", "line_number": 1}]})
        escalated, cmd, out = _run(tmp_path, monkeypatch, base, _bl({}), [".secrets.baseline"], capsys)
        assert escalated is False
        assert "b.py" in cmd and "--all-files" not in cmd
        assert "Targeted pre-commit rescan: .secrets.baseline entries changed for 1 file(s); scanning 2 file(s)" in out
        assert (
            selection_budget.escalation_carve_out(
                {selection_budget.PRECOMMIT_PHASE_NAME: 200.0}, precommit_escalated=escalated
            )
            == 0.0
        )


class TestSettingsChangeStillEscalates:
    def test_plugins_change_runs_all_files(self, tmp_path, monkeypatch, capsys) -> None:
        escalated, cmd, out = _run(tmp_path, monkeypatch, _bl({}), _bl({}, plugins="B"), [".secrets.baseline"], capsys)
        assert escalated is True
        assert "--all-files" in cmd
        assert "docs/contracts/presubmit-tool-pin-escalation.yaml" in out
        assert "Decision 170" not in out


class TestUnreadableBaselineFailsClosed:
    def test_non_json_head_runs_all_files(self, tmp_path, monkeypatch, capsys) -> None:
        escalated, cmd, _out = _run(tmp_path, monkeypatch, _bl({}), "not json", [".secrets.baseline"], capsys)
        assert escalated is True and "--all-files" in cmd
# timing trial, never merged
