"""The rule that lets a contract's table rows move to one data file (rec-7530; amends Decision 275 clause 3).

The Decision's number is resolved from docs/decisions-index.json by the entry's title, never hard-coded.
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
_RULE = "A contract at its size budget may move the rows of its table, whole, to one data file"


def _corpus() -> str:
    return (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")


def _number() -> int:
    rows = json.loads((_REPO / "docs/decisions-index.json").read_text(encoding="utf-8"))["decisions"]
    hits = [r["number"] for r in rows if (r.get("title") or "").startswith(_RULE) and r["live"]]
    assert len(hits) == 1, hits
    return hits[0]


def _clauses(entry: str) -> dict[int, str]:
    body = entry.split("**Decision:**", 1)[1].split("**Options considered:**", 1)[0]
    parts = re.split(r"(?m)^(\d+)\. ", body)[1:]
    return {int(n): " ".join(text.split()) for n, text in zip(parts[::2], parts[1::2], strict=True)}


def test_rows_rule_is_recorded() -> None:
    entry = decision_entry(_corpus(), _number())
    found = re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL)
    assert found is not None
    envelope = yaml.safe_load(found.group(1))
    assert envelope["amends"] == [166, 275] and envelope["kind"]["value"] == "direction"
    clauses = _clauses(entry)
    assert list(clauses) == [1, 2, 3, 4]
    for words in (
        "all rows of a table",
        "a move of only some rows",
        "a second rows file for one contract",
        "stay forbidden",
        "one part ships and another does not are outside this rule",
    ):
        assert words in clauses[1], words
    for words in (
        "A row in both files fails it",
        "still adds an amendment_log row",
        "needs the operator's approval still need it",
    ):
        assert words in clauses[2], words
    assert "the contracts class's line and byte limits" in clauses[3] and "only a new Decision raises them" in clauses[3]


def test_amended_entries_point_to_the_rule() -> None:
    corpus, number = _corpus(), _number()
    notes = [line for line in decision_entry(corpus, 275).splitlines() if line.startswith("> **Amended by Decision")]
    assert any(f"Amended by Decision {number} (" in line and "clause 3" in line for line in notes)
    notes = [line for line in decision_entry(corpus, 166).splitlines() if line.startswith("[Amendment ")]
    assert any(f"Decision {number} cl.3" in line and "class row of its own" in line for line in notes)
