"""Drift guards for the AGENTS.md rules added by plan agent-instruction-rules."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).parent.parent
AGENTS = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
CANARY = "[hook_canary]"


def test_canary_literal_named_in_agents_md() -> None:
    assert CANARY in AGENTS


def test_named_verdict_command_exists() -> None:
    assert "scripts.checks.validation_result --verify-head" in AGENTS
    source = (ROOT / "scripts" / "checks" / "validation_result.py").read_text(encoding="utf-8")
    assert '"--verify-head"' in source


def test_gh_not_claimed_uninstalled() -> None:
    assert "deliberately not installed" not in AGENTS
    assert "gh CLI may ship with the cloud image" in AGENTS


def test_full_tier_launch_is_a_tracked_background_task() -> None:
    paragraphs = [" ".join(p.split()) for p in AGENTS.split("\n\n")]
    named = [p for p in paragraphs if "10-min foreground cap" in p]
    assert len(named) == 1
    paragraph = named[0]
    assert "`run_in_background: true`" in paragraph
    assert "`timeout: 7200000`" in paragraph
    assert "never `&`/`nohup`/`setsid`" in paragraph
    assert "with a 2 h limit" not in AGENTS


def test_three_working_rules_for_new_work_are_stated() -> None:
    flat = " ".join(AGENTS.split())
    for line in (
        "- **Workflows and text:** a new workflow never acts on the text of a pull request, issue or comment.",
        "- **Approvals:** code that reads a person's approval reads it through the `human_approval` port.",
        (
            "- **Instructions:** instructions to agents live in AGENTS.md, CLAUDE.md, `.claude/`, `docs/contracts/` and "
            "`ontheloop/guidance/`, never among a folder's code or test files."
        ),
    ):
        assert flat.count(line) == 1, line
