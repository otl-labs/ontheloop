"""Mirror test for Decision 307 (PLAN-agent-own-github-identity, rec-6292): the entry amends Decision 217 cl.3."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from scripts.decisions_md import extract_entry_envelope
from tests.fixtures.decision_entry import decision_entry

REPO = Path(__file__).resolve().parents[3]
PLAN_SLUG = "agent-own-github-identity"
TITLE_START = "Agents act on GitHub under an identity of their own"


def _text() -> str:
    return (REPO / "docs" / "DECISIONS.md").read_text(encoding="utf-8")


def _entry_number(text: str) -> int:
    index = json.loads((REPO / "docs" / "decisions-index.json").read_text(encoding="utf-8"))["decisions"]
    found: list[int] = []
    for row in index:
        if not str(row["title"]).startswith(TITLE_START) or 217 not in row["amends"]:
            continue
        envelope = extract_entry_envelope(decision_entry(text, int(row["number"])))
        if envelope and envelope.get("plan") == PLAN_SLUG and envelope.get("status") == "Decided":
            if (envelope.get("kind") or {}).get("value") == "direction":
                found.append(int(row["number"]))
    assert len(found) == 1, found
    return found[0]


def test_decision_217_clause_3_is_amended_by_the_agent_identity_decision() -> None:
    text = _text()
    n = _entry_number(text)
    amended = [ln for ln in decision_entry(text, 217).splitlines() if ln.startswith(f"> **Amended by Decision {n} (")]
    assert len(amended) == 1 and "Clause 3" in amended[0]
    assert f"Decision {n} narrows it for agent merges" in decision_entry(text, 83)
    assert f"now reads through Decision {n} cl.2" in decision_entry(text, 233)


def test_change_surface_token_basis_names_the_agent_identity_decision() -> None:
    n = _entry_number(_text())
    data = yaml.safe_load((REPO / "docs" / "contracts" / "project-configuration.yaml").read_text(encoding="utf-8"))
    rows = [r for r in data["settings"] if r.get("id") == "ports.change_surface.github.token"]
    assert len(rows) == 1
    basis = rows[0]["basis"]
    assert f"Decision {n} clause 2" in basis
    assert "Decision 217 clause 3" not in basis
