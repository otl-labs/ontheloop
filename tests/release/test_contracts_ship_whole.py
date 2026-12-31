"""The contracts that each part of rec-5589 finished stay whole: no split row for this repository's own part (T4.40 c32)."""

from __future__ import annotations

from pathlib import Path

from scripts.checks.contracts import release_table

REPO = Path(__file__).resolve().parents[2]


def test_the_persona_inference_and_port_contracts_ship_whole() -> None:
    table = release_table.load(REPO / release_table.CONTRACT_REL)
    names = ("executor-personas", "inference-provider", "ports")
    rows = {name: table.resolve(f"docs/contracts/{name}.yaml") for name in names}
    assert rows == dict.fromkeys(names, release_table.Row("bucket", "release_schema_defaults"))
