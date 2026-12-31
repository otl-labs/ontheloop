"""rec-7840, rec-3998: the why and the point to reconsider stand where an agent meets each of four rules."""

from pathlib import Path

import pytest

from scripts import test_coverage_checker
from tests.fixtures.decision_entry import live_block

ROOT = Path(__file__).resolve().parents[2]


def _norm(text: str) -> str:
    return " ".join(line.lstrip("#> ") for line in text.splitlines() if line.strip()).replace("  ", " ")


def _text(rel: str) -> str:
    return _norm((ROOT / rel).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("rel", "words"),
    [
        (
            ".claude/commands/implement.md",
            (
                "Medium and Low findings should be filed as recommendations using "
                "`bin/venv-python -m scripts.ops_data_portal --file-rec ...`, not fixed on the spot. Why: "
                "we're still building the MVP, and fixing them at once brought a new review with new findings, without end. "
                "Reconsider before the loop works on them by itself, "
                "or once a fix clearly brings fewer findings than it settles."
            ),
        ),
        (
            ".github/workflows/codeql.yml",
            (
                "The security scan runs on every change. Why: agents take the easy way out, and use one exception to argue "
                "for the next. Reconsider if the scans hold up other work."
            ),
        ),
    ],
)
def test_rule_states_why_and_when_to_reconsider(rel: str, words: str) -> None:
    assert words in _text(rel)


def test_coverage_rule_states_why_and_when_to_reconsider() -> None:
    assert test_coverage_checker.COVERAGE_WHY == (
        "Every changed file has 100% test coverage. Why: AI makes tests cheap to write, so there's no reason not to. "
        "Whether a test checks what it claims is a separate problem. Reconsider if running the tests becomes the "
        "bottleneck."
    )


def test_file_length_decision_states_the_current_why() -> None:
    block = live_block((ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8"), 128)
    if block is None:
        return
    words = _norm(block)
    assert "The limit still helps those models" in words
    assert "but that is no longer the main reason" in words
    assert "so agents can read any of them whole and we need no system to pick out the relevant parts" in words
    assert (
        "Reconsider once agents can do that by themselves, and maintaining the limit becomes a disproportionate overhead"
        in words
    )


def test_plan_asks_once_about_a_questioned_rule() -> None:
    assert (
        "**A rule whose why is missing or outdated.** When the request, a finding or your own draft questions a rule "
        "and the rule's why is missing or outdated, ask the human once. The plan puts the answer next to the rule, "
        "with a point to reconsider. Never go looking for other rules' whys." in _text(".claude/commands/plan.md")
    )
