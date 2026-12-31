"""Both parts of a sample persona index under a fixture root, with an optional release table (rec-7809)."""

from __future__ import annotations

from pathlib import Path

import yaml

from scripts.checks.contracts import release_table
from scripts.personas import persona_index
from tests.fixtures.project_root import with_own_roles
from tests.fixtures.source_registry import write_registry

SHIPS, OURS = "docs/contracts/personas/a.yaml", "docs/contracts/personas/b.yaml"
CLASSES = {"files": {SHIPS: {"split": ["core_engine", "repository_only"], "rec": "rec-1"}, OURS: "repository_only"}}

# (the shipped part's contract, the own part's contract, the finding expected with {0}/{1} for the two parts' paths)
PLACEMENT_CASES: list[tuple[str, str, str | None]] = [
    (SHIPS, OURS, None),
    (OURS, OURS, "{0} persona 'a': its contract does not ship, so its row belongs in {1}"),
    (SHIPS, SHIPS, "{1} persona 'b': its contract ships, so its row belongs in {0}"),
]


def write_persona_parts(root: Path, shipped_contract: str, own_contract: str, classes: dict | None = CLASSES) -> None:
    """Persona a in the shipped part and persona b in the project's own part, each naming the given contract."""
    index = {
        "fixture_kind": {},
        "capability_vocabulary": {"capabilities": []},
        "personas": [{"persona": "a", "contract": shipped_contract}],
    }
    part = {
        "fixture_personas": [],
        "apply_verdict_personas": [],
        "owning_items": {"personas": {}, "capabilities": {}},
        "personas": [{"persona": "b", "contract": own_contract}],
    }
    with_own_roles(root)
    write_registry(root, [])
    docs = [(persona_index.rels()[0], index), (persona_index.rels()[1], part)]
    for rel, doc in docs + ([(release_table.CONTRACT_REL, classes)] if classes else []):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(yaml.safe_dump(doc), encoding="utf-8")
