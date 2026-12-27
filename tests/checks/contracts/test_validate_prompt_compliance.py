"""Tests for validate_prompt_compliance()."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts import prompt_compliance
from scripts.checks.contracts.validate_prompt_compliance import validate_prompt_compliance
from tests.fixtures.declared_outcome import declared
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401


class TestValidatePromptCompliance:
    """Tests for validate_prompt_compliance()."""

    def test_passes_when_no_violations(self, tmp_path: Path) -> None:
        """No failures when compliance checker reports no violations (YAML-sourced discovery)."""
        skill_dir = tmp_path / ".claude" / "skills" / "implement"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "## Behavioural Invariants\n```yaml\nretro_lite_per_step: true\n```\n",
            encoding="utf-8",
        )

        mock_compliance = MagicMock()
        mock_compliance.get_behavioural_invariant_sources.return_value = [".claude/skills/*/SKILL.md"]
        mock_compliance.parse_invariants.return_value = {"retro_lite_per_step": True}
        mock_compliance.parse_retro_lite_log.return_value = []
        mock_compliance.parse_execution_state.return_value = None
        mock_compliance.check_retro_lite_compliance.return_value = []

        with (
            patch("scripts.checks.contracts.validate_prompt_compliance._load_prompt_compliance", return_value=mock_compliance),
            patch("scripts.checks._common.ROOT", tmp_path),
        ):
            failed: list[str] = []
            validate_prompt_compliance(failed)

        assert failed == []

    def test_fails_when_violations_found(self, tmp_path: Path) -> None:
        """Appends to failed list when compliance violations are found (YAML-sourced discovery)."""
        skill_dir = tmp_path / ".claude" / "skills" / "implement"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "## Behavioural Invariants\n```yaml\nretro_lite_per_step: true\n```\n",
            encoding="utf-8",
        )

        mock_compliance = MagicMock()
        mock_compliance.get_behavioural_invariant_sources.return_value = [".claude/skills/*/SKILL.md"]
        mock_compliance.parse_invariants.return_value = {"retro_lite_per_step": True}
        mock_compliance.parse_retro_lite_log.return_value = []
        mock_compliance.parse_execution_state.return_value = {"total_steps": 5, "current_step": 1}
        mock_compliance.check_retro_lite_compliance.return_value = ["retro_lite_per_step: expected 5 entries, found 0"]

        with (
            patch("scripts.checks.contracts.validate_prompt_compliance._load_prompt_compliance", return_value=mock_compliance),
            patch("scripts.checks._common.ROOT", tmp_path),
        ):
            failed: list[str] = []
            validate_prompt_compliance(failed)

        assert len(failed) == 1
        assert "Prompt compliance check" in failed[0]

    def test_skips_when_compliance_not_found(self) -> None:
        """No failures when prompt_compliance.py is absent."""
        with patch("scripts.checks.contracts.validate_prompt_compliance._load_prompt_compliance", return_value=None):
            failed: list[str] = []
            validate_prompt_compliance(failed)

        assert failed == []


def test_declares_what_it_could_judge(fixture_project: Path) -> None:
    """Without a session state no rule can judge a prompt, so files read are not files examined."""
    for name in ("a", "b"):
        (fixture_project / name).write_text("", encoding="utf-8")
    compliance = MagicMock()
    compliance.get_behavioural_invariant_sources.return_value = ["a", "b"]
    compliance.parse_invariants.side_effect = lambda path: {"retro_lite_per_step": True} if path.name == "a" else {}
    compliance.check_retro_lite_compliance.return_value = []
    loader = "scripts.checks.contracts.validate_prompt_compliance._load_prompt_compliance"
    with patch(loader, return_value=compliance):
        compliance.parse_execution_state.return_value = {"total_steps": 0}
        assert declared(validate_prompt_compliance) == ("examined", 1)
        compliance.parse_execution_state.return_value = None
        assert declared(validate_prompt_compliance)[0] == "skipped"
    with patch(loader, return_value=None):
        assert declared(validate_prompt_compliance)[0] == "skipped"


def test_judges_prompts_without_the_log_store(fixture_project: Path) -> None:
    compliance = MagicMock()
    compliance.get_behavioural_invariant_sources.return_value = []
    compliance.parse_execution_state.return_value = None
    loader = "scripts.checks.contracts.validate_prompt_compliance._load_prompt_compliance"
    with patch(loader, return_value=compliance), patch.dict("sys.modules", {"scripts.s3_log_store": None}):
        failed: list[str] = []
        validate_prompt_compliance(failed)
    assert failed == []


@pytest.fixture
def real_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check runs the real rules over the fixture project's skill files."""
    monkeypatch.setattr(prompt_compliance, "get_behavioural_invariant_sources", lambda: [".claude/skills/*/SKILL.md"])
    monkeypatch.setattr(
        "scripts.checks.contracts.validate_prompt_compliance._load_prompt_compliance", lambda: prompt_compliance
    )


def _skill(root: Path, name: str, invariants: str) -> None:
    path = root / ".claude" / "skills" / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(f"## Behavioural Invariants\n```yaml\n{invariants}\n```\n", encoding="utf-8")


def _state(root: Path) -> None:
    (root / "logs").mkdir()
    (root / "logs" / ".execution-state.json").write_text('{"total_steps": 0, "current_step": 0}', encoding="utf-8")


@pytest.mark.parametrize("has_state", [True, False])
@pytest.mark.usefixtures("real_rules")
def test_declares_zero_when_no_rule_reads_a_key(
    fixture_project: Path, has_state: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file that sets only invariants no rule reads, or switches a read one off, is not examined."""
    _skill(fixture_project, "unread", "preflight_run: true")
    _skill(fixture_project, "switched-off", "retro_lite_per_step: false")
    if has_state:
        _state(fixture_project)
    assert declared(validate_prompt_compliance) == ("examined", 0)
    assert "0 of 2 file(s) judged" in capsys.readouterr().out


@pytest.mark.usefixtures("real_rules")
def test_counts_only_the_files_a_rule_judges(fixture_project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _skill(fixture_project, "unread", "preflight_run: true")
    _skill(fixture_project, "read", "preflight_run: true\nretro_lite_per_step: true")
    assert declared(validate_prompt_compliance)[0] == "skipped"
    assert "0 of 2 file(s) judged" in capsys.readouterr().out
    _state(fixture_project)
    assert declared(validate_prompt_compliance) == ("examined", 1)
    assert "1 of 2 file(s) judged" in capsys.readouterr().out
