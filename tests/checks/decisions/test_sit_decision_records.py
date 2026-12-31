"""The SIT and catalog-on-RDS Decisions (rec-5024): entries, envelopes, dated notes, account rule, roadmap items.

Numbers come from the headings, never hard-coded, so a renumber at merge keeps one source.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from scripts.decisions_md import iter_decision_sections
from tests.fixtures.decision_entry import authored_bytes, cap_bytes, decision_entry, live_block

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]
_SIT_HEADING = re.compile(r"^## Decision (\d+): SIT is stood up now", re.MULTILINE)
_RDS_HEADING = re.compile(r"^## Decision (\d+): The DuckLake catalog moves to RDS", re.MULTILINE)
_SIT_NOTED = (24, 73, 77, 126, 144, 202, 237, 242)
_RDS_NOTED = (107, 214)


def _decisions_text() -> str:
    return (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")


def _numbers(text: str) -> tuple[int, int]:
    sit, rds = _SIT_HEADING.search(text), _RDS_HEADING.search(text)
    assert sit is not None and rds is not None, "both new Decision headings must exist"
    return int(sit.group(1)), int(rds.group(1))


def _envelope(entry: str) -> dict:
    return yaml.safe_load(re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL).group(1))


def _noting_paragraph(entry: str, phrase: str) -> str:
    """The one paragraph carrying the note, wherever later dated notes push it."""
    paragraphs = [p for p in entry.rstrip().removesuffix("---").rstrip().split("\n\n") if phrase in p]
    assert len(paragraphs) == 1, (phrase, len(paragraphs))
    return paragraphs[0]


def test_sit_notes_survive_a_later_note_on_the_same_entry() -> None:
    entry = "Body.\n\nDecision 9 fires here.\n\nA later dated note.\n\n---\n"
    assert _noting_paragraph(entry, "Decision 9 fires") == "Decision 9 fires here."
    with pytest.raises(AssertionError):
        _noting_paragraph(entry, "absent phrase")
    with pytest.raises(AssertionError):
        _noting_paragraph(entry + "\n\nDecision 9 fires again.", "Decision 9 fires")


def _rds_directly_above_sit(numbers: list[int], rds: int, sit: int) -> bool:
    """Newest-first heading order: RDS sits immediately above SIT, wherever later Decisions push the pair."""
    return rds in numbers and sit in numbers and numbers.index(rds) + 1 == numbers.index(sit)


def test_rds_directly_above_sit_survives_a_newer_decision() -> None:
    assert _rds_directly_above_sit([253, 252, 251], 253, 252)
    assert _rds_directly_above_sit([255, 254, 253, 252, 251], 253, 252)
    assert not _rds_directly_above_sit([253, 254, 252], 253, 252)
    assert not _rds_directly_above_sit([252, 253], 253, 252)
    assert not _rds_directly_above_sit([254, 251], 253, 252)


def test_sit_and_rds_decisions_and_notes() -> None:
    text = _decisions_text()
    sit, rds = _numbers(text)
    assert rds == sit + 1
    headings = re.findall(r"^## Decision (\d+):", text, re.MULTILINE)
    assert _rds_directly_above_sit([int(n) for n in headings], rds, sit)

    for number, amends, kind in ((sit, list(_SIT_NOTED), "direction"), (rds, list(_RDS_NOTED), "mechanism")):
        entry = decision_entry(text, number)
        assert authored_bytes(entry) <= cap_bytes()
        envelope = _envelope(entry)
        assert envelope["number"] == number and envelope["status"] == "Decided"
        assert envelope["amends"] == amends and envelope["kind"]["value"] == kind

    expected = {214: f"Amended by Decision {rds} (", 107: f"Amended by Decision {rds} (", 84: f"Decision {rds} moves"}
    expected |= dict.fromkeys(_SIT_NOTED, f"Amended by Decision {sit} (")
    expected[249] = f"Decision {sit} fires"
    for number, phrase in expected.items():
        naming = (rds,) if number in _RDS_NOTED else (sit,) if number in _SIT_NOTED else ()
        block = live_block(text, number, naming=naming)
        if block is None:
            continue
        note = _noting_paragraph(block, phrase)
        other = sit if str(rds) in phrase else rds
        assert not re.search(rf"Decision {other}\b", note), (number, "cites the other new Decision")


def test_account_rule_and_tier_gating() -> None:
    contract = yaml.safe_load((_REPO / "docs/contracts/environment-taxonomy.yaml").read_text(encoding="utf-8"))
    rule = " ".join(contract["single_account_rule"].split())
    assert "Only the SIT items of roadmap T2.57 and T2.58 author multi-account infrastructure" in rule
    assert "live_full is not a trigger" in rule
    for item in contract["general_conformance"]:
        assert "do not author multi-account" not in " ".join(str(item).split())
    axis = contract["axis_a"]
    assert "deterministic guard" in " ".join(axis["SIT"]["apply_gating"].split())
    assert " ".join(axis["PROD"]["apply_gating"].split()).startswith("promote-only")


def test_sit_roadmap_items() -> None:
    roadmap = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))
    items = {i["id"]: i for i in roadmap["tier_items"]}
    assert "T2.57" in items and "T2.58" in items
    assert "T2.57" in items["T2.58"]["depends_on"]
    for item in (items["T2.57"], items["T2.58"]):
        leads = [re.match(r"(rec-\d+):", c["text"]) for c in item["exit_criteria"]]
        assert all(leads), item["id"]
        ids = [m.group(1) for m in leads]
        assert len(ids) == len(set(ids)), item["id"]
    status = {c["id"]: c["status"] for c in items["T2.57"]["exit_criteria"]}
    assert status["c1"] == "met" and status["c2"] == "met"


_PROMOTION_TITLE = "A batch that passes its full tests and SIT's checks goes to PROD"


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_promotion_to_prod_needs_no_operator_approval() -> None:
    text = _decisions_text()
    numbers = [int(m.group(1)) for m, block in iter_decision_sections(text) if _PROMOTION_TITLE in block.splitlines()[0]]
    assert len(numbers) == 1, "exactly one promotion Decision heading must exist"
    number = numbers[0]
    envelope = _envelope(decision_entry(text, number))
    assert envelope["number"] == number and envelope["status"] == "Decided"
    assert envelope["amends"] == [24, 249, 252, 254, 296] and envelope["kind"]["value"] == "direction"
    for amended in envelope["amends"]:
        block = live_block(text, amended, naming=(number,))
        if block is not None:
            assert _noting_paragraph(block, f"**Amended by Decision {number} (")

    contract = yaml.safe_load((_REPO / "docs/contracts/environment-taxonomy.yaml").read_text(encoding="utf-8"))
    prod = _flat(contract["axis_a"]["PROD"]["apply_gating"])
    roadmap = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))
    item = next(i for i in roadmap["tier_items"] if i["id"] == "T2.58")
    c3 = _flat(next(c["text"] for c in item["exit_criteria"] if c["id"] == "c3"))
    for row in (prod, c3):
        assert f"Decision {number}" in row and "with no operator approval" in row, row
        assert "waits for one" in row and "behind" not in row, row
    assert "human gate" not in _flat(item["intent"]) and "with no operator approval" in _flat(item["intent"])

    sit = _flat(contract["axis_a"]["SIT"]["apply_gating"])
    assert "once for each batch of main" in sit
    t257 = next(i for i in roadmap["tier_items"] if i["id"] == "T2.57")
    criteria = {c["id"]: _flat(c["text"]) for c in t257["exit_criteria"]}
    assert "every batch of main" in _flat(t257["intent"]) and "every batch of main" in criteria["c6"]
    assert "a baseline that no batch writes" in criteria["c8"]
    assert "a throwaway catalog copy for each batch" in _flat(item["intent"])
    journal = next(c for c in roadmap["candidate_decisions"] if c["id"] == "CD.47")
    assert "a SIT batch's writes are thrown away" in _flat(journal["detail"])
