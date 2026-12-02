"""Tests for src/schemas/rec.py (T0.12 exit criteria)."""

from __future__ import annotations

import typing

import pytest
from pydantic import ValidationError

from src.schemas.annotations import DqAcceptedValues, DqNotNull
from src.schemas.rec import RecPayload, RecRecord

_KNOWN_GOOD_REC = {
    "id": "rec-720",
    "title": "Update TelemetryAgentInvocations docstring to include cron_workflow invocation type",
    "source": "code-review",
    "effort": "XS",
    "priority": "Medium",
    "status": "open",
    "automatable": True,
    "file": "scripts/telemetry_schemas.py",
    "context": (
        "TelemetryAgentInvocations class docstring at line 330 says 'One row per scheduled agent "
        "Lambda invocation' but workflow_run_id was added in cc-scheduled-agents-phase-3 to support "
        "Claude Code cron_workflow trigger (non-Lambda). Any agent reading the docstring for context "
        "will incorrectly assume Lambda-only scope for this table."
    ),
    "acceptance": (
        "grep -A1 'class TelemetryAgentInvocations' scripts/telemetry_schemas.py | grep -iE 'cron_workflow|claude code'"
    ),
    "risk": "low",
    "created_timestamp": "2026-05-09 00:00:00.000000",
    "last_updated_timestamp": "2026-05-09 21:55:56.127000",
}


def test_recpayload_validates_known_good_dict() -> None:
    rec = RecPayload(**_KNOWN_GOOD_REC)
    assert rec.id == "rec-720"
    assert rec.status == "open"
    assert rec.effort == "XS"


def test_recpayload_rejects_invalid_status() -> None:
    bad = dict(_KNOWN_GOOD_REC, status="done")
    with pytest.raises(ValidationError):
        RecPayload(**bad)


def test_recpayload_rejects_invalid_effort() -> None:
    bad = dict(_KNOWN_GOOD_REC, effort="XXL")
    with pytest.raises(ValidationError):
        RecPayload(**bad)


def test_recpayload_annotated_metadata_extractable() -> None:
    hints = typing.get_type_hints(RecPayload, include_extras=True)

    status_meta = typing.get_args(hints["status"])
    dq_types = {type(m) for m in status_meta if isinstance(m, (DqNotNull, DqAcceptedValues))}
    assert DqNotNull in dq_types
    assert DqAcceptedValues in dq_types

    effort_meta = typing.get_args(hints["effort"])
    dq_effort = {type(m) for m in effort_meta if isinstance(m, (DqNotNull, DqAcceptedValues))}
    assert DqNotNull in dq_effort
    assert DqAcceptedValues in dq_effort


def test_recpayload_id_pattern() -> None:
    bad = dict(_KNOWN_GOOD_REC, id="bad-id")
    with pytest.raises(ValidationError):
        RecPayload(**bad)


def test_recpayload_accepts_agent_prefix() -> None:
    ok = dict(_KNOWN_GOOD_REC, id="agent-001")
    rec = RecPayload(**ok)
    assert rec.id == "agent-001"


def test_recpayload_ignores_extra_fields() -> None:
    extra = dict(_KNOWN_GOOD_REC, execution_result="success", unknown_field="x")
    rec = RecPayload(**extra)
    assert not hasattr(rec, "execution_result")


def test_recpayload_requires_all_core_fields() -> None:
    minimal = {k: v for k, v in _KNOWN_GOOD_REC.items() if k != "title"}
    with pytest.raises(ValidationError):
        RecPayload(**minimal)


class TestRecRecord:
    """Tests for Recommendation Pydantic schema validation."""

    def test_valid_minimal_recommendation(self) -> None:
        """Valid recommendation with only required fields."""
        data = {
            "id": "rec-001",
            "date": "2026-04-09",
            "title": "Test recommendation",
            "source": "code-review",
            "effort": "S",
            "priority": "High",
            "status": "open",
            "automatable": True,
            "risk": "low",
            "file": "src/test.py",
            "context": "This is a test",
            "acceptance": "grep -q 'pattern' file.py",
        }
        rec = RecRecord.model_validate(data)
        assert rec.id == "rec-001"
        assert rec.status == "open"

    def test_valid_complete_recommendation(self) -> None:
        """Valid recommendation with all fields."""
        data = {
            "id": "rec-042",
            "date": "2026-04-09",
            "title": "Complete recommendation",
            "source": "executor-supervision",
            "effort": "M",
            "priority": "Critical",
            "status": "closed",
            "automatable": True,
            "risk": "high",
            "file": "scripts/executor/plan.py",
            "context": "Full context here",
            "acceptance": "test command",
            "dependencies": ["rec-001", "rec-002"],
            "tags": ["critical", "executor"],
            "resolution": "Implemented successfully",
            "execution_result": "success",
            "execution_date": "2026-04-09T20:00:00Z",
            "execution_branch": "agent/rec-042",
            "execution_pr_url": "https://github.com/org/repo/pull/123",
            "execution_steps": 3,
            "failure_step": None,
            "failure_reason": None,
            "execution_steps_attempted": 3,
            "execution_steps_total": 3,
        }
        rec = RecRecord.model_validate(data)
        assert rec.id == "rec-042"
        assert rec.status == "closed"

    def test_rejects_dec_id_format(self) -> None:
        """Reject IDs starting with dec- prefix."""
        data = {
            "id": "dec-001",
            "status": "open",
        }
        with pytest.raises(ValidationError, match="Invalid ID prefix: dec-001"):
            RecRecord.model_validate(data)

    def test_rejects_empty_id(self) -> None:
        """Reject an empty ID."""
        with pytest.raises(ValidationError, match="ID cannot be empty"):
            RecRecord.model_validate({"id": "", "status": "open"})

    def test_rejects_invalid_status_value(self) -> None:
        """Rejects status values outside the enforced Literal domain."""
        for bad_status in ("done", "Decided", "Unknown", ""):
            data = {"id": "rec-001", "status": bad_status}
            with pytest.raises(ValidationError):
                RecRecord.model_validate(data)

    def test_accepts_valid_status_values(self) -> None:
        """Accepts all five valid lifecycle states."""
        for status in ("open", "closed", "failed", "declined", "superseded"):
            rec = RecRecord.model_validate({"id": "rec-001", "status": status})
            assert rec.status == status

    def test_accepts_any_effort_value(self) -> None:
        """Accepts any effort string for legacy compatibility."""
        data = {
            "id": "rec-001",
            "status": "open",
            "effort": "HUGE",
        }
        rec = RecRecord.model_validate(data)
        assert rec.effort == "HUGE"

    def test_accepts_any_priority_value(self) -> None:
        """Accepts any priority string for legacy compatibility."""
        data = {
            "id": "rec-001",
            "status": "open",
            "priority": "Urgent",
        }
        rec = RecRecord.model_validate(data)
        assert rec.priority == "Urgent"

    def test_accepts_any_risk_value(self) -> None:
        """Accepts any risk string for legacy compatibility."""
        data = {
            "id": "rec-001",
            "status": "open",
            "risk": "extreme",
        }
        rec = RecRecord.model_validate(data)
        assert rec.risk == "extreme"

    def test_rejects_missing_status(self) -> None:
        """Rejects when required status field is missing."""
        data = {
            "id": "rec-001",
        }
        with pytest.raises(ValidationError):
            RecRecord.model_validate(data)

    def test_ignores_extra_fields(self) -> None:
        """Extra fields are silently ignored (extra='ignore') for backward compat with legacy warehouse rows."""
        data = {
            "id": "rec-001",
            "status": "open",
            "foo": "unknown field",
            "legacy_field": 123,
        }
        rec = RecRecord.model_validate(data)
        assert rec.id == "rec-001"
        assert not hasattr(rec, "foo")

    def test_accepts_scd2_timestamp_fields(self) -> None:
        """Accepts SCD2 timestamp metadata fields (view-only dedup columns must not be present)."""
        data = {
            "id": "rec-001",
            "status": "open",
            "created_timestamp": "2026-05-01 21:00:16.050000",
            "last_updated_timestamp": "2026-05-01 21:05:17.351000",
        }
        rec = RecRecord.model_validate(data)
        assert rec.id == "rec-001"
        assert rec.created_timestamp == "2026-05-01 21:00:16.050000"

    def test_ignores_row_num_field(self) -> None:
        """row_num is a view-only SCD2 artifact; model ignores it (extra='ignore')."""
        data = {"id": "rec-001", "status": "open", "row_num": 1}
        rec = RecRecord.model_validate(data)
        assert rec.id == "rec-001"
        assert not hasattr(rec, "row_num")

    def test_ignores_rn_alias_field(self) -> None:
        """_rn is a view-only SCD2 artifact; model ignores it (extra='ignore')."""
        data = {"id": "rec-001", "status": "open", "_rn": "1"}
        rec = RecRecord.model_validate(data)
        assert rec.id == "rec-001"
        assert not hasattr(rec, "_rn")

    def test_accepts_long_title(self) -> None:
        """Accepts long titles for legacy compatibility."""
        data = {
            "id": "rec-001",
            "status": "open",
            "title": "x" * 200,
        }
        rec = RecRecord.model_validate(data)
        assert len(rec.title) == 200
