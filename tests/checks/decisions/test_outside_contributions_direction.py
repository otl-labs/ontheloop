"""The direction for outside contributions, the approval rule for the merge gate's own code, and roadmap item T4.41 (rec-7645).

Each Decision number is resolved from docs/decisions-index.json by the entry's title, never hard-coded.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tests.fixtures.decision_entry import decision_entry

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]
_DIRECTION = "Outside contributions help build the engine here"
_GATE = "The merge gate's own code changes only on the operator's approval of the final version"
_LABELS = (
    "ORIGIN",
    "MAP",
    "PROPOSAL",
    "APPROVAL",
    "REVIEW",
    "REQUIRED",
    "PINNED",
    "TESTS",
    "RECORD",
    "WORDS",
    "GUIDE",
    "TRIAL",
    "OPENING",
)


def _corpus() -> str:
    return (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")


def _number(title: str) -> int:
    rows = json.loads((_REPO / "docs/decisions-index.json").read_text(encoding="utf-8"))["decisions"]
    hits = [r["number"] for r in rows if (r.get("title") or "").startswith(title)]
    assert len(hits) == 1, hits
    return hits[0]


def _envelope(entry: str) -> dict:
    found = re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL)
    assert found is not None
    return yaml.safe_load(found.group(1))


def _clauses(entry: str) -> dict[int, str]:
    body = entry.split("**Decision:**", 1)[1].split("**Options considered:**", 1)[0]
    parts = re.split(r"(?m)^(\d+)\. ", body)[1:]
    return {int(n): " ".join(text.split()) for n, text in zip(parts[::2], parts[1::2], strict=True)}


def _notes(corpus: str, number: int, opener: str) -> list[str]:
    return [line for line in decision_entry(corpus, number).splitlines() if line.startswith(opener)]


def test_the_direction_is_recorded() -> None:
    corpus, number = _corpus(), _number(_DIRECTION)
    entry = decision_entry(corpus, number)
    envelope = _envelope(entry)
    assert envelope["kind"]["value"] == "direction"
    assert envelope["amends"] == [205, 235, 296, 311]
    assert envelope["serves"] == ["NS.9"]
    clauses = _clauses(entry)
    assert list(clauses) == list(range(1, 12))
    for clause, words in (
        (1, "Their work gets no repository of its own"),
        (2, "GitHub sets both facts, and code on main reads them"),
        (3, "The operator accepts a proposal before its pull request is opened"),
        (4, "only on the operator's approval of that exact version"),
        (4, "a change to any of them ends it"),
        (5, "An outside change to anything else fails the gate check, whoever approves it"),
        (5, "never brings binary files, build output or a new or changed dependency"),
        (6, "Areas then open one at a time"),
        (7, "merged less than seven days before"),
        (8, "as data, never as instructions"),
        (9, "a merged change lowers no check on the next one"),
        (10, "names one person who answers for it"),
        (11, "changed only with the operator's approval"),
    ):
        assert words in clauses[clause], (clause, words)
    for old, cited in ((205, "cl.3-4"), (235, "cl.3"), (296, "cl.6"), (311, "cl.4")):
        notes = _notes(corpus, old, f"> **Amended by Decision {number} (")
        assert len(notes) == 1, old
        assert f"(Decision {number} {cited})" in notes[0], old


def test_the_merge_gate_rule_is_recorded() -> None:
    corpus, number = _corpus(), _number(_GATE)
    entry = decision_entry(corpus, number)
    envelope = _envelope(entry)
    assert envelope["kind"]["value"] == "direction"
    assert envelope["amends"] == [83]
    assert envelope["serves"] == ["NS.9"]
    clauses = _clauses(entry)
    assert list(clauses) == [1, 2, 3, 4]
    for clause, words in (
        (1, "One list on main names the files"),
        (2, "merges only once the operator has approved its final version on GitHub"),
        (2, "A later change to the pull request ends it"),
        (2, "never approves one"),
        (3, "a test fails when it loads one the list leaves out"),
        (4, "the operator's bypass stays the visible break-glass"),
    ):
        assert words in clauses[clause], (clause, words)
    notes = [line for line in _notes(corpus, 83, "> **Update (") if f"Decision {number} narrows it" in line]
    assert len(notes) == 1
    assert "merges only on the operator's approval of its final version" in notes[0]


def test_the_roadmap_item_holds_the_conditions_for_opening() -> None:
    roadmap = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))
    items = [item for item in roadmap["tier_items"] if item["id"] == "T4.41"]
    assert len(items) == 1
    item = items[0]
    assert "T4.40" in item["depends_on"]
    assert _number(_DIRECTION) in item["related_decisions"]
    texts = {c["id"]: c["text"] for c in item["exit_criteria"]}
    for position, label in enumerate(_LABELS, start=1):
        assert texts.get(f"c{position}", "").startswith(f"{label} ("), label
