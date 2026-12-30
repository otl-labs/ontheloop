"""Tests for the monitor_closed_probes projection of scripts/schema_to_field_semantics.py: what the writer's closing check
reads instead of the source registry, which the writer's bundle does not carry."""

from __future__ import annotations

import pytest
import yaml

from scripts import schema_to_field_semantics as gen
from scripts.ops_portal.rec_write_guidance import load_source_registry
from scripts.ops_portal.registered_probes import monitor_closed_prefixes
from scripts.paths.roles import role
from src.row_rules.closure_record import control_segments

pytestmark = pytest.mark.unit


def test_the_projection_carries_every_registered_prefix() -> None:
    """The committed file, read the way the writer reads it, gives back each argv prefix the registry declares."""
    committed = yaml.safe_load(role("field_semantics").read_text(encoding="utf-8"))
    listed = committed["ops_tables"]["ops_recommendations"]["monitor_closed_probes"]
    registered = {e["canonical_id"]: monitor_closed_prefixes(e["canonical_id"]) for e in load_source_registry()}
    read_back = {source: [control_segments(probe) for probe in probes] for source, probes in listed.items()}
    assert read_back == {s: [[list(p)] for p in prefixes] for s, prefixes in registered.items() if prefixes}
    assert read_back


def test_only_the_recs_table_carries_the_projection() -> None:
    tables = gen.generate()["ops_tables"]
    assert [name for name, table in tables.items() if "monitor_closed_probes" in table] == ["ops_recommendations"]
