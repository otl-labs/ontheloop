"""SIT may hold PROD's data before PROD joins the Organization; only promotion waits for it (rec-7976)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts.decisions_md import iter_decision_sections
from scripts.roadmap.platform_roadmap import PlatformRoadmapState, load
from tests.fixtures.decision_entry import decision_entry, live_block
from tests.fixtures.platform_roadmap_state import _LIVE_ROADMAP

_DECISIONS = Path(__file__).resolve().parents[2] / "docs/DECISIONS.md"
_TITLE = "PROD's data may be copied to SIT before PROD joins the Organization"


def _number(text: str) -> int:
    found = [int(match.group(1)) for match, block in iter_decision_sections(text) if _TITLE in block.splitlines()[0]]
    assert len(found) == 1, found
    return found[0]


def _ids(items) -> set[str]:
    return {i.id for i in items}


def test_only_promotion_waits_for_prod_to_join() -> None:
    doc = load(_LIVE_ROADMAP).model_copy(deep=True)
    by_id = {i.id: i for i in doc.tier_items}
    sit, train = by_id["T2.57"], by_id["T2.58"]
    assert "T2.57" in train.depends_on
    assert [(e.ref, e.once) for e in train.start_edges] == [("T2.57", "in_progress")]
    train.status = "not_started"
    sit.status = "not_started"
    assert "T2.58" in _ids(PlatformRoadmapState(doc).compute_blocked())
    sit.status = "in_progress"
    assert "T2.58" in _ids(PlatformRoadmapState(doc).eligible_items())

    number = _number(_DECISIONS.read_text(encoding="utf-8"))
    c3 = next(c.text for c in train.exit_criteria if c.id == "c3")
    assert c3.endswith(f"It starts only once T2.57 c10, c12 and c13 are met (Decision {number}).")
    criteria = {c.id: c.text for c in sit.exit_criteria}
    assert [criteria[c].split(":")[0] for c in ("c10", "c12", "c13")] == ["rec-5059", "rec-5065", "rec-5066"]


def test_the_entry_and_its_notes_carry_the_new_order() -> None:
    text = _DECISIONS.read_text(encoding="utf-8")
    number = _number(text)
    entry = decision_entry(text, number)
    envelope = yaml.safe_load(re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL).group(1))
    assert envelope["number"] == number and envelope["status"] == "Decided"
    assert envelope["amends"] == [202, 252, 330] and envelope["kind"]["value"] == "direction"
    flat = " ".join(entry.split())
    assert "PROD being a member of the Organization is not one of them" in flat
    assert "PROD's account trail is retired once everything that reads it is proven on the organisation trail" in flat

    says = {
        202: "both trails record PROD from the day it joins",
        252: "both trails record PROD from the day it joins",
        330: "promotion also waits until PROD is a member of the Organization",
    }
    for amended, phrase in says.items():
        block = live_block(text, amended, naming=(number,))
        if block is not None:
            notes = [p for p in block.split("\n\n") if f"**Amended by Decision {number} (" in p]
            assert len(notes) == 1 and phrase in notes[0], (amended, notes)
