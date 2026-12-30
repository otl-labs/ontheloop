"""check_source_registry holds each persona index row in the part its contract's release class decides (rec-7809)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks.contracts import release_table
from scripts.checks.ops_governance.check_source_registry import check_source_registry
from scripts.personas import persona_index
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import with_own_roles
from tests.fixtures.source_registry import write_registry

SHIPS, OURS = "docs/contracts/personas/a.yaml", "docs/contracts/personas/b.yaml"
CLASSES = {"files": {SHIPS: {"split": ["core_engine", "repository_only"], "rec": "rec-1"}, OURS: "repository_only"}}


@pytest.mark.parametrize(
    ("shipped", "own", "expected"),
    [
        (SHIPS, OURS, None),
        (OURS, OURS, "{0} persona 'a': its contract does not ship, so its row belongs in {1}"),
        (SHIPS, SHIPS, "{1} persona 'b': its contract ships, so its row belongs in {0}"),
    ],
)
def test_a_persona_row_stands_in_the_part_its_contract_decides(
    fixture_project: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    shipped: str,
    own: str,
    expected: str | None,
) -> None:
    index = {
        "fixture_kind": {},
        "capability_vocabulary": {"capabilities": []},
        "personas": [{"persona": "a", "contract": shipped}],
    }
    part = {
        "fixture_personas": [],
        "apply_verdict_personas": [],
        "owning_items": {"personas": {}, "capabilities": {}},
        "personas": [{"persona": "b", "contract": own}],
    }
    with_own_roles(fixture_project)
    write_registry(fixture_project, [])
    for rel, doc in zip((*persona_index.rels(), release_table.CONTRACT_REL), (index, part, CLASSES)):
        (fixture_project / rel).parent.mkdir(parents=True, exist_ok=True)
        (fixture_project / rel).write_text(yaml.safe_dump(doc), encoding="utf-8")
    failed: list[str] = []
    check_source_registry(failed)
    out = capsys.readouterr().out
    if expected is None:
        assert failed == [] and "belongs in" not in out
    else:
        assert failed and expected.format(*persona_index.rels()) in out


def test_without_a_release_table_no_row_is_judged(
    fixture_project: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    index = {
        "fixture_kind": {},
        "capability_vocabulary": {"capabilities": []},
        "personas": [{"persona": "a", "contract": OURS}],
    }
    part = {
        "fixture_personas": [],
        "apply_verdict_personas": [],
        "owning_items": {"personas": {}, "capabilities": {}},
        "personas": [],
    }
    with_own_roles(fixture_project)
    write_registry(fixture_project, [])
    for rel, doc in zip(persona_index.rels(), (index, part)):
        (fixture_project / rel).parent.mkdir(parents=True, exist_ok=True)
        (fixture_project / rel).write_text(yaml.safe_dump(doc), encoding="utf-8")
    check_source_registry([])
    assert "belongs in" not in capsys.readouterr().out
