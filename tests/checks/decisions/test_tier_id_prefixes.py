"""The decision id Decision (rec-5566, audit RB-05): issuer prefixes and the id grammar it delegates.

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
_TITLE = "A decision id names its issuer -- otl-NNN for On The Loop's decisions and dec-NNN for a project's own"
_KEY = "docs/contracts/decision-entry.yaml#id_grammar"


def _decision_number() -> int:
    rows = json.loads((_REPO / "docs/decisions-index.json").read_text(encoding="utf-8"))["decisions"]
    hits = [r["number"] for r in rows if (r.get("title") or "").startswith(_TITLE)]
    assert len(hits) == 1, hits
    return hits[0]


def _grammar() -> dict:
    return yaml.safe_load((_REPO / "docs/contracts/decision-entry.yaml").read_text(encoding="utf-8"))["id_grammar"]


def test_tier_b_and_c_prefixes_are_recorded() -> None:
    text = (_REPO / "docs/DECISIONS.md").read_text(encoding="utf-8")
    entry = decision_entry(text, _decision_number())
    envelope = yaml.safe_load(re.search(r"```yaml\n(.*?)\n```", entry, re.DOTALL).group(1))
    assert envelope["kind"]["value"] == "direction"
    assert envelope["amends"] == [196]
    assert [d["key"] for d in envelope["delegates"]] == [_KEY]
    decision = " ".join(entry.split("**Decision:**", 1)[1].split("**Options considered:**", 1)[0].split())
    assert re.findall(r"(?:^|\s)(\d)\. \*\*", decision) == [str(i) for i in range(1, 8)]
    for phrase in (
        "An id's prefix names who issued the decision, never the tier it sits in",
        "a release's Tier B ids carry `otl` and an adopter's Tier C ids carry `dec`",
        "a clause is `<id>#c<clause>` (`otl-196#c6`)",
        "An id is never reused, renumbered or given a release version",
        "Only this repository mints `otl` ids: `otl-N` is Decision N",
        "Here `dec-N` and `otl-N` name one record",
        "cites On The Loop's decisions only by `otl` id",
        "an upgrade never changes what it does silently",
        "the override never moves to the successor",
        "Adopter failures are rare by design",
        "only a material change trips clause 5",
    ):
        assert phrase in decision, phrase
    assert _grammar()["issuers"] == ["otl", "dec"]
    note = f"> **Amended by Decision {_decision_number()} ("
    assert note in decision_entry(text, 196)


@pytest.mark.parametrize(
    ("raw", "ok"),
    [
        ("otl-196", True),
        ("dec-001", True),
        ("otl-084", True),
        ("otl-1000", True),
        ("otl-196#c6", True),
        ("otl-196#c12", True),
        ("OTL-196", False),
        ("otl_196", False),
        ("otl-96", False),
        ("otl-0196", False),
        ("otl-000", False),
        ("otl-196#c0", False),
        ("otl-196.6", False),
        ("adr-001", False),
        ("D196", False),
        ("dec:196", False),
        ("otl-196#c06", False),
        ("otl-196#c", False),
    ],
)
def test_id_grammar_accepts_canonical_ids_only(raw: str, ok: bool) -> None:
    grammar = _grammar()
    assert re.search(r"\(\?P<issuer>([^)]*)\)", grammar["pattern"]).group(1).split("|") == grammar["issuers"]
    assert bool(re.fullmatch(grammar["pattern"], raw)) is ok
