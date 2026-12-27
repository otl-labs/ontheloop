"""Every declared rule names an enforcer that exists (rec-4597)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import prompt_compliance
from scripts.checks.contracts.validate_prompt_compliance import validate_prompt_compliance
from tests.fixtures.declared_outcome import declared
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401

_LOADER = "scripts.checks.contracts.validate_prompt_compliance._load_prompt_compliance"


@pytest.fixture(autouse=True)
def _real_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prompt_compliance, "get_behavioural_invariant_sources", lambda: [".claude/skills/*/SKILL.md"])
    monkeypatch.setattr(_LOADER, lambda: prompt_compliance)


def _skill(root: Path, name: str, body: str) -> None:
    path = root / ".claude" / "skills" / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(body, encoding="utf-8")


def _block(rules: str) -> str:
    return f"# Skill\n\n## Behavioural Invariants\n```yaml\n{rules}\n```\n"


def _hook(root: Path, wired: bool, exists: bool) -> None:
    hooks = root / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    if exists:
        (hooks / "guard.py").write_text("", encoding="utf-8")
    command = "bin/venv-python .claude/hooks/guard.py" if wired else "true"
    settings = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": command}]}]}}
    (root / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")


def _run() -> list[str]:
    failed: list[str] = []
    validate_prompt_compliance(failed)
    return failed


@pytest.mark.parametrize("value", ["true", "none", "", "validate_no_such_check", "[validate_plan_documents]"])
def test_declared_invariant_without_evaluator_is_reported(
    fixture_project: Path, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _skill(fixture_project, "planning", _block(f"critique_gate: validate_plan_documents\npreflight_run: {value}"))
    assert _run() == ["Prompt compliance check"]
    out = capsys.readouterr().out
    assert ".claude/skills/planning/SKILL.md: preflight_run:" in out
    assert "critique_gate" not in out


@pytest.mark.parametrize(("wired", "exists", "passes"), [(True, True, True), (True, False, False), (False, True, False)])
def test_a_hook_counts_only_when_wired_and_present(fixture_project: Path, wired: bool, exists: bool, passes: bool) -> None:
    _hook(fixture_project, wired, exists)
    _skill(fixture_project, "planning", _block("never_on_main: .claude/hooks/guard.py"))
    assert (_run() == []) is passes


def test_a_block_with_no_readable_rule_is_reported(fixture_project: Path) -> None:
    _skill(fixture_project, "planning", _block(": : bad yaml"))
    assert _run() == ["Prompt compliance check"]


def test_declares_the_rules_it_read(fixture_project: Path) -> None:
    _skill(fixture_project, "plain", "# Skill\n")
    assert declared(validate_prompt_compliance) == ("examined", 0)
    _skill(fixture_project, "planning", _block("a: validate_plan_documents\nb: validate_plan_documents"))
    assert declared(validate_prompt_compliance) == ("examined", 2)


def test_skips_when_the_reader_is_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_LOADER, lambda: None)
    assert declared(validate_prompt_compliance)[0] == "skipped"
