"""CONCERN: src/common/event_usage_fields.py -- the usage verbs' derived output columns."""

from __future__ import annotations

from pathlib import Path

import yaml

from src.common import event_usage_fields as fields
from src.common.ducklake_event_read_verbs import PERSONA_RUNS_SQL
from src.common.ducklake_reader_client import VERB_FIELDS

_BY_VERB = {
    "model_usage_rollup": fields.MODEL_USAGE_FIELDS,
    "tool_use_rollup": fields.TOOL_USE_FIELDS,
    "session_startup_baseline": fields.STARTUP_BASELINE_FIELDS,
    "session_tree_rollup": fields.TREE_ROLLUP_FIELDS,
    "friction_signature_counts": fields.FRICTION_SIGNATURE_FIELDS,
    "persona_runs_window": fields.PERSONA_RUN_FIELDS,
}


def test_each_tuple_is_unique_and_precedes_the_stamps_in_verb_fields() -> None:
    for verb, columns in _BY_VERB.items():
        assert len(set(columns)) == len(columns)
        assert VERB_FIELDS[verb] == (*columns, "generations", "conflicted_grain_keys", "derivation_conflicted")


def test_no_usage_column_carries_content_cost_or_a_summed_total() -> None:
    banned = ("content", "cost", "tokens_total")
    assert not [c for columns in _BY_VERB.values() for c in columns if any(b in c for b in banned)]


_CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "contracts" / "ducklake_telemetry_reader.yaml"


def test_reader_contract_declares_the_persona_runs_verb() -> None:
    contract = yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))
    invariant = next(i for i in contract["audit_invariants"] if i.startswith("Persona runs verb"))
    assert "persona_runs_window" in invariant
    assert "session_transcript_keys" in invariant and "transcript_row_count" in invariant
    assert "persona_tool_calls_window" in invariant
    logged = [e for e in contract["amendment_log"] if "PLAN-persona-runs-read" in str(e.get("summary"))]
    assert len(logged) == 1 and "persona_runs_window" in logged[0]["summary"]
    assert logged[0]["change_class"] == "field_add" and logged[0]["semantic_break"] is False


def test_persona_runs_declare_tenant_and_project_ids() -> None:
    assert fields.PERSONA_RUN_FIELDS[-2:] == ("tenant_id", "project_id")
    select = PERSONA_RUNS_SQL.split(" SELECT pr.persona AS persona", 1)[1]
    assert "pr.tenant_id AS tenant_id, pr.project_id AS project_id" in select
    contract = yaml.safe_load(_CONTRACT.read_text(encoding="utf-8"))
    invariant = next(i for i in contract["audit_invariants"] if i.startswith("Persona runs verb"))
    sentence = invariant.split("session_transcript_keys (session_id", 1)[0]
    assert "tenant_id and project_id" in sentence


def test_transcript_key_fields_match_the_key_verb_and_carry_no_content() -> None:
    columns = fields.TRANSCRIPT_KEY_FIELDS
    assert len(set(columns)) == len(columns)
    assert VERB_FIELDS["session_transcript_keys"] == columns
    assert not [c for c in columns if "content" in c]


def test_persona_tool_fields_match_the_tool_verb_and_carry_no_content() -> None:
    columns = fields.PERSONA_TOOL_FIELDS
    assert len(set(columns)) == len(columns)
    assert VERB_FIELDS["persona_tool_calls_window"] == (
        *columns,
        "generations",
        "conflicted_grain_keys",
        "derivation_conflicted",
    )
    assert not [c for c in columns if "content" in c or "cost" in c]
