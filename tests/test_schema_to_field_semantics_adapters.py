"""Tests for the adapters.ducklake block of the generated field_semantics.yaml (rec-6153, Decision 301 cl.3).

Split from tests/test_schema_to_field_semantics.py, which sits at its SLOC budget.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location("schema_to_field_semantics", _ROOT / "scripts" / "schema_to_field_semantics.py")
_mod = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(_mod)  # type: ignore[union-attr]

_MOVED_KEYS = ("tables", "fields", "derivation_timing", "partition_transforms", "connection_settings", "maintenance_policy")


def test_generated_top_level_is_port_neutral() -> None:
    doc = _mod.generate()
    for key in _MOVED_KEYS:
        assert key not in doc, f"DuckLake-only key {key!r} sits at the generated top level"
    assert set(doc["adapters"]) == {"ducklake"}
    assert {"connection_settings", "maintenance_policy", "smoke_harness"} <= set(doc["adapters"]["ducklake"])
    assert {"tables", "fields", "derivation_timing", "partition_transforms"} <= set(
        doc["adapters"]["ducklake"]["smoke_harness"]
    )


def test_header_names_every_contract_table() -> None:
    lines = _mod._generated_header().splitlines()
    assert len(lines) == 6
    assert lines[0].startswith("# GENERATED")
    for table_id in _mod._CONTRACT_TABLE_IDS:
        assert table_id in lines[1]
    assert f"{len(_mod._CONTRACT_TABLE_IDS)} Class A tables" in lines[1]
    assert _mod._SIDECAR_PATH.relative_to(_ROOT).as_posix() in lines[2]
    lineage = yaml.safe_load((_ROOT / "docs" / "contracts" / "source-lineage.yaml").read_text(encoding="utf-8"))
    assert "monitor_closed_probes" in lines[3] and " and ".join(lineage["allowed_values"]["registry_roles"]) in lines[3]
