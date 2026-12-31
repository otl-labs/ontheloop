"""Content tests: docs/contracts/coordinator.yaml carries the operator's general ways of working (rec-7845) and the
Claude projects profile's re-verified facts (rec-5075)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

_ROOT = Path(__file__).parents[3]


def _load(name: str) -> dict[str, Any]:
    return yaml.safe_load((_ROOT / "docs" / "contracts" / name).read_text(encoding="utf-8"))


_DOC = _load("coordinator.yaml")
_PROFILE = _load("coordinator-harness-claude-projects.yaml")


def _at(path: str) -> str:
    node: Any = _DOC
    for part in path.split("."):
        node = node[part]
    return " ".join(yaml.safe_dump(node, width=10**6, allow_unicode=True).split())


@pytest.mark.parametrize(
    ("path", "phrases"),
    [
        ("lifecycle.split_rule", ("One plan solves one rec",)),
        ("lifecycle.steps", ("templates.signoff_card", "after critique returns PROCEED", "cross_workspace.overlap")),
        ("roles.structure", ("may start one helper to draft", "pushes nothing, runs no gate")),
        ("roles.build_worker", ("never amends its own plan",)),
        (
            "routing.table",
            (
                "halts.owned_red",
                "nobody works around it",
                "how to carry out an intent the operator has stated",
                "hard to reverse",
            ),
        ),
        ("standing_authorisation", ("Merge only this repository's own pull requests",)),
        ("always_ask.items", ("a new CI job", "Loosened or removed tests, assertions or checks", ".github/CODEOWNERS")),
        ("always_ask.unenforced_rules", ("is code that stops it", "file a rec for the missing check")),
        ("halts.owned_red", ("one deferral line naming that rec", "whose files cannot be told, still blocks")),
        ("coordinator_operations.playbook_version", ("Before you start a worker or make a ruling", "read it again")),
        ("coordinator_operations.worker_brief", ("hook canary", "a plan or a build, never both")),
        ("coordinator_operations.worker_pool", ("No workspace has a fixed share", "security work, then", "drafting helper")),
        ("coordinator_operations.parallelism", ("one at a time, on the coordinator's word",)),
        ("coordinator_operations.other_coordinators", ("message each other directly", "never the operator's approval")),
        ("build_conventions", ("the build does not wait for it",)),
        ("operator_communication", ("Never ask the operator to run git", "planned, being built or live")),
        ("templates.signoff_card", ("Lasts:", "Easy to undo:", "Red flag:", "Your approvals:")),
        ("templates.standing_instructions", ("Check-ins:",)),
    ],
)
def test_playbook_carries_the_general_rulings(path: str, phrases: tuple[str, ...]) -> None:
    text = _at(path)
    for phrase in phrases:
        assert phrase in text, (path, phrase)


def test_old_words_the_rulings_replaced_are_gone() -> None:
    text = " ".join((_ROOT / "docs" / "contracts" / "coordinator.yaml").read_text(encoding="utf-8").split())
    for phrase in ("cannot be reached directly", "not something to mechanise", "IAM or infrastructure fork"):
        assert phrase not in text, phrase


def test_harness_profile_facts_are_current() -> None:
    facts = {fact["id"]: fact["fact"] for fact in _PROFILE["facts"]}
    assert "Threads load user settings only" not in facts["settings-loading"]
    assert "permission deny list are not in force" in facts["settings-loading"]
    assert "both reach a thread's first turn" in facts["hook-output-timing"]
    assert {"worker-cap", "coordinator-messages", "operator-view"} <= set(facts)
