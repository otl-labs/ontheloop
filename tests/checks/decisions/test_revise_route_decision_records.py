"""The sandbox REVISE-route Decision (rec-5205): entry, envelope, reversal conditions, 183's and 154's stubs, taxonomy text.

Scoped to the new Decision's own block, found by its header text; the number comes from the heading so later Decisions
never turn this red.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tests.fixtures.decision_entry import decision_entry

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]
_HEADING = re.compile(
    r"^## Decision (\d+): A sandbox plan-reviewer REVISE on a push waits for the tf-gated-apply", re.MULTILINE
)
_PLAN = "PLAN-sandbox-reviewer-revise-route"


def _decisions_text() -> str:
    return (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")


def _number(text: str) -> int:
    match = _HEADING.search(text)
    assert match is not None, "the REVISE-route Decision heading must exist"
    return int(match.group(1))


def test_decision_entry_envelope_and_reversal_conditions() -> None:
    text = _decisions_text()
    number = _number(text)
    entry = decision_entry(text, number)
    envelope = yaml.safe_load(re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL).group(1))
    assert envelope["number"] == number and envelope["amends"] == [154, 183]
    assert envelope["kind"]["value"] == "direction"
    assert "{{" not in entry
    reversal = entry[entry.index("```yaml reversal-conditions") :]
    for condition in ("rubber-stamp", "missed-defect", "rejected-reapplied"):
        assert f"id: {condition}" in reversal


@pytest.mark.parametrize("amended", [183])
def test_amended_entries_carry_a_note_naming_the_plan(amended: int) -> None:
    # Decision 183 compacted (rec-5446): its note retired with its body, and its stub names this Decision instead.
    text = _decisions_text()
    stub = decision_entry(text, amended)
    assert "**Status:** Superseded" in stub and f"Decision {_number(text)}" in stub


def test_compacted_154_stub_names_the_revise_route_decision() -> None:
    text = _decisions_text()
    stub = decision_entry(text, 154)
    assert "**Status:** Superseded" in stub and f"Decision {_number(text)}" in stub


def test_taxonomy_names_no_revise_route_on_an_apply() -> None:
    """The route this Decision added ended with the one-approval Decision; its entry carries that amended-by line."""
    text = _decisions_text()
    entry = decision_entry(text, _number(text))
    amended = [line for line in entry.splitlines() if line.startswith("> **Amended by Decision ")]
    assert any("no apply run starts the plan review or reads its answer" in line for line in amended)
    taxonomy = yaml.safe_load((_REPO / "docs/contracts/environment-taxonomy.yaml").read_text(encoding="utf-8"))
    sandbox = taxonomy["axis_a"]["sandbox"]
    gating = " ".join(sandbox["apply_gating"].split())
    assert "no plan review runs on an apply" in gating and "ended the REVISE route of Decision" in gating
    gated = " ".join(str(taxonomy["axis_a"]["sandbox_gated_apply"]).split())
    assert "the push path has no REVISE route" in gated and "one approval for every plan" in gated
