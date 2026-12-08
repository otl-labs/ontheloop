"""The per-plane released-version rule (rec-5567, audit RB-15): the entry, its notes on Decisions 185 and 196, T4.24 c3.

N is resolved from docs/decisions-index.json by the entry's title, never hard-coded.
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
_TITLE = "The released-version rule binds per plane"
_LAYOUT_TITLE = "This repository configures itself the way an adopter will"
_PIN = "config/engine_pin.yaml"


def _decision_number(title: str = _TITLE) -> int:
    rows = json.loads((_REPO / "docs/decisions-index.json").read_text(encoding="utf-8"))["decisions"]
    hits = [r["number"] for r in rows if (r.get("title") or "").startswith(title)]
    assert len(hits) == 1, hits
    return hits[0]


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_decision_185_binds_per_plane_and_names_pin_file() -> None:
    n = _decision_number()
    text = (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")
    entry = decision_entry(text, n)
    envelope = yaml.safe_load(re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL).group(1))
    assert envelope["kind"]["value"] == "direction"
    assert envelope["amends"] == [185, 196]
    decision = _flat(entry.split("**Decision:**", 1)[1].split("**Options considered:**", 1)[0])
    assert re.findall(r"(?:^|\s)(\d)\. \*\*", decision) == [str(i) for i in range(1, 9)]
    for phrase in (
        "they replace its last sentence, the trigger, and the rest of cl.3 stands",
        "Clause 8 amends Decision 196 cl.8",
        "never the tree it judges or edits: a release once one exists, and on the cloud host the promoted artifact set",
        "the cloud executor binds first",
        "installed means the artifact set the promotion train carried",
        "never `$LATEST` or an unqualified state machine",
        "binds from the executor's first autonomous run against this repository, the loop host's (T4.1)",
        "so that run waits for T2.58 c3",
        "here Decision 292 cl.3's installed release reads as this set",
        "before any public release, the checks and hooks a release ships run here from the build config/engine_pin.yaml names",
        "Decision 294 cl.4 reads that build as the pinned release",
        "Repository-only checks and every test keep running the working tree",
        "Already bound",
        "loads the installed kernel, never the target tree (T4.22 c5)",
        "joins Decision 117 boundary_patterns when it is created",
        "only the operator merges one, and the pin it replaces judges it",
        "rolling its pin back to the last good one",
        "has no flag or environment override on the executor's path",
        "membership edges, snapshot and the otl init specification are MVP work on the live release item (rec-5562)",
        "The per-file decision split and otl init itself stay post-MVP on T4.24",
    ):
        assert phrase in decision, phrase

    note = _flat(decision_entry(text, 185))
    assert f"**Amended by Decision {n} (" in note
    assert _PIN in note.split(f"**Amended by Decision {n} (", 1)[1]

    note196 = _flat(decision_entry(text, 196)).split(f"**Amended by Decision {n} (", 1)
    assert len(note196) == 2 and "Clause 8's sequencing changes" in note196[1]

    items = yaml.safe_load((_REPO / "docs/ROADMAP-PLATFORM.yaml").read_text(encoding="utf-8"))["tier_items"]
    c3 = next(c for c in next(i for i in items if i["id"] == "T4.24")["exit_criteria"] if c["id"] == "c3")
    layout = _decision_number(_LAYOUT_TITLE)
    assert f"Decision {n}" in c3["text"] and "pinned requirement set" in c3["text"]
    assert f"Decision {layout} cl.7" in c3["text"] and _PIN not in c3["text"]
    assert "first_of(concurrency above 1, package ships)" not in c3["text"]
