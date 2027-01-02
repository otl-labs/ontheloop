"""The rec loop's rules agree with each other: the Decision, its notes on earlier entries and the roadmap rows (rec-8136)."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.decisions_md import iter_decision_sections
from tests.fixtures.decision_entry import live_block

_REPO = Path(__file__).resolve().parents[2]
_TITLE = "A small job runs the rec loop first"
_AMENDS = [39, 185, 229, 241, 247, 296, 324, 330]
_HELD = ("T4.1", "T4.19", "T4.20")
_CLAUSES = {
    "The engine is open.": ("T4.1, T4.19 and T4.20 are on hold behind T4.42", "2027-04-30"),
    "The batch.": ("human_approval", "never from the rec queue", "one at a time", "set aside"),
    "Whose yes.": ("T4.42 c11", "The operator approves every plan until they turn the check on"),
    "Who acts.": ("never PlatformDev", "Decision 324 cl.2", "Decision 117 boundary paths"),
    "Before the first unattended run.": ("T4.42 c3 to c13", "only the operator merges", "Decision 330 cl.1"),
}
_SAFETY = {
    "c3": "ONE AT A TIME",
    "c4": "OFF SWITCH",
    "c5": "CAPS",
    "c6": "IDENTITY",
    "c7": "MERGE",
    "c8": "HOSTILE TEXT",
    "c9": "PINNED BUILD",
    "c10": "RECORD",
    "c11": "PLAN CHECK",
    "c12": "ONE STORY",
    "c13": "WHERE ITS CODE RUNS",
}


def _flat(text: object) -> str:
    return " ".join(str(text).split())


def test_decision_notes_and_roadmap_agree() -> None:
    text = (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")
    found = [(int(m.group(1)), block) for m, block in iter_decision_sections(text) if _TITLE in block.splitlines()[0]]
    assert len(found) == 1, "exactly one rec loop Decision heading must exist"
    number, entry = found[0]
    envelope = yaml.safe_load(entry.split("```yaml\n", 1)[1].split("```", 1)[0])
    assert envelope["number"] == number and envelope["status"] == "Decided"
    assert envelope["kind"]["value"] == "direction" and envelope["amends"] == _AMENDS
    flat = _flat(entry)
    for title, phrases in _CLAUSES.items():
        clause = flat.split(f"**{title}**", 1)[1].split("**", 1)[0]
        assert not [p for p in phrases if p not in clause], (title, clause)
    for amended in _AMENDS:
        block = live_block(text, amended, naming=(number,))
        if block is not None:
            assert f"**Amended by Decision {number} (" in block, amended

    roadmap = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))
    items = {i["id"]: i for i in roadmap["tier_items"]}
    for held in _HELD:
        assert f"On hold (Decision {number} cl.3" in _flat(items[held]["note"]), held
    for untied in ("T4.11", "T4.13", "T4.15"):
        assert not set(_HELD) & set(items[untied]["depends_on"]), untied
    job = items["T4.42"]
    assert "T4.42" in items["T4.19"]["depends_on"] and {"T4.11", "T4.13", "T4.15", "T4.21", "T4.31"} <= set(job["depends_on"])
    criteria = {c["id"]: _flat(c["text"]) for c in job["exit_criteria"]}
    assert not {k: v for k, v in _SAFETY.items() if not criteria.get(k, "").startswith(v)}
