"""The rule for which decisions a release ships, its approval gate and the include list (rec-6869; amends Decision 196 cl.5).

Each Decision number is resolved from docs/decisions-index.json by the entry's title, never hard-coded.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from scripts.roadmap import approval_routing
from tests.fixtures.decision_entry import decision_entry

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]
_RULE = "A release ships a decision when a shipped mechanism declares a typed enforces edge to it"
_GATE = "Who approves the list of decisions a release ships"
_INCLUDE = "config/release/tier_b_include.yaml"


def _rows() -> list[dict]:
    return json.loads((_REPO / "docs/decisions-index.json").read_text(encoding="utf-8"))["decisions"]


def _entry(title: str) -> tuple[int, str]:
    hits = [r["number"] for r in _rows() if (r.get("title") or "").startswith(title)]
    assert len(hits) == 1, hits
    return hits[0], decision_entry((_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8"), hits[0])


def _envelope(entry: str) -> dict:
    found = re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL)
    assert found is not None
    return yaml.safe_load(found.group(1))


def _clauses(entry: str) -> str:
    return " ".join(entry.split("**Decision:**", 1)[1].split("**Options considered:**", 1)[0].split())


def _include() -> dict:
    return yaml.safe_load((_REPO / _INCLUDE).read_text(encoding="utf-8"))


def _problems(data: dict, live: set[int], pattern: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for row in data["include"]:
        found = re.fullmatch(pattern, row["id"])
        if not found or found["issuer"] != "otl" or found["clause"]:
            out.append(f"{row['id']}: not a whole-decision otl id")
        elif int(found["number"]) not in live:
            out.append(f"{row['id']}: not a live decision")
        if row["id"] in seen:
            out.append(f"{row['id']}: listed twice")
        if set(row) != {"id", "reason"} or not str(row.get("reason") or "").strip():
            out.append(f"{row['id']}: needs exactly an id and a reason")
        seen.add(row["id"])
    return out


def _pattern() -> str:
    return yaml.safe_load((_REPO / "docs/contracts/decision-entry.yaml").read_text(encoding="utf-8"))["id_grammar"]["pattern"]


def _live() -> set[int]:
    return {r["number"] for r in _rows() if not r["superseded_by"]}


def test_membership_rule_is_recorded() -> None:
    number, entry = _entry(_RULE)
    envelope = _envelope(entry)
    assert envelope["kind"]["value"] == "direction"
    assert envelope["amends"] == [196]
    assert [(d["key"], d["change_rule"]) for d in envelope["delegates"]] == [(f"{_INCLUDE}#include", "operator_approval")]
    text = _clauses(entry)
    for phrase in (
        "is never an edge",
        "only when superseding that decision should switch the mechanism off or change what it requires",
        "Declaring nothing is a defect, never read as enforcing nothing",
        "Edges and rows hold ids only",
        "is never followed to the successor",
    ):
        assert phrase in text, phrase
    old = decision_entry((_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8"), 196)
    assert f"> **Amended by Decision {number} (" in old


def test_membership_gate_is_recorded_and_the_include_list_is_gated() -> None:
    number, entry = _entry(_GATE)
    envelope = _envelope(entry)
    assert envelope["kind"]["value"] == "direction"
    assert envelope["amends"] == [279]
    old = decision_entry((_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8"), 279)
    assert f"> **Amended by Decision {number} (" in old
    gated = yaml.safe_load((_REPO / "docs/contracts/approval-routing.yaml").read_text(encoding="utf-8"))["gated"]
    assert _INCLUDE in gated["files"]
    routed = approval_routing.gated_changes(approval_routing.load_map(_REPO, None), _REPO, "HEAD", None, [_INCLUDE])
    assert (_INCLUDE, "gated.files") in routed


def test_include_rows_name_live_decisions_with_a_reason() -> None:
    data = _include()
    assert data["schema_version"] == 1 and data["include"]
    assert _problems(data, _live(), _pattern()) == []


@pytest.mark.parametrize(
    ("row", "problem"),
    [
        ({"id": "dec-196", "reason": "x"}, "not a whole-decision otl id"),
        ({"id": "otl-196#c4", "reason": "x"}, "not a whole-decision otl id"),
        ({"id": "otl-101", "reason": "x"}, "not a live decision"),
        ({"id": "otl-196", "reason": " "}, "needs exactly an id and a reason"),
        ({"id": "otl-196"}, "needs exactly an id and a reason"),
    ],
)
def test_a_bad_include_row_is_reported(row: dict, problem: str) -> None:
    assert any(problem in p for p in _problems({"include": [row]}, _live(), _pattern()))
