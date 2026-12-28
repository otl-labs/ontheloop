"""Tests for src/schemas/decision.py (T0.12 exit criteria)."""

from __future__ import annotations

import typing
from pathlib import Path

import pytest
from pydantic import ValidationError

from scripts.ops_portal._common import decisions_jsonl
from src.schemas.annotations import DqAcceptedValues, DqNotNull
from src.schemas.decision import DecisionPayload, DecisionRecord
from tests.fixtures.project_root import fixture_project  # noqa: F401

_KNOWN_GOOD_DECISION = {
    "id": "dec-027",
    "decision_id": 27,
    "title": "Git Bash venv Activation Fix via setup.py",
    "status": "Decided",
    "problem": "Git Bash could not activate the venv due to Windows-style path separators.",
    "decision_text": "Implement idempotent fix_venv_activate_for_git_bash() in setup.py.",
    "context": "Pure Python automation is platform-agnostic and does not depend on shell availability.",
    "decided_date": "",
    "related_decisions": [],
    "related_decisions_v2": "",
    "created_timestamp": "2026-04-28 15:01:28.529000",
    "last_updated_timestamp": "2026-04-28 15:01:28.529000",
}


def test_decisionpayload_validates_known_good_dict() -> None:
    dec = DecisionPayload(**_KNOWN_GOOD_DECISION)
    assert dec.id == "dec-027"
    assert dec.decision_id == 27
    assert dec.title == "Git Bash venv Activation Fix via setup.py"


def test_decisionpayload_rejects_invalid_id() -> None:
    bad = dict(_KNOWN_GOOD_DECISION, id="decision-027")
    with pytest.raises(ValidationError):
        DecisionPayload(**bad)


def test_decisionpayload_dual_write_invariant() -> None:
    ok = dict(_KNOWN_GOOD_DECISION, id="dec-050", decision_id=50)
    dec = DecisionPayload(**ok)
    assert dec.id == "dec-050"
    assert dec.decision_id == 50

    bad = dict(_KNOWN_GOOD_DECISION, id="dec-050", decision_id=51)
    with pytest.raises(ValidationError, match="Dual-write invariant"):
        DecisionPayload(**bad)


def test_decisionpayload_annotated_metadata_extractable() -> None:
    hints = typing.get_type_hints(DecisionPayload, include_extras=True)

    id_meta = typing.get_args(hints["id"])
    assert any(isinstance(m, DqNotNull) for m in id_meta)

    status_meta = typing.get_args(hints["status"])
    assert any(isinstance(m, DqAcceptedValues) for m in status_meta)


def test_decisionpayload_coerces_empty_related_v2() -> None:
    dec = DecisionPayload(**_KNOWN_GOOD_DECISION)
    assert dec.related_decisions_v2 is None


def test_decisionpayload_accepts_none_optional_fields() -> None:
    minimal = dict(_KNOWN_GOOD_DECISION, problem=None, decision_text=None, context=None)
    dec = DecisionPayload(**minimal)
    assert dec.problem is None


def test_decisionpayload_ignores_extra_fields() -> None:
    extra = dict(_KNOWN_GOOD_DECISION, unknown_legacy_field="x")
    dec = DecisionPayload(**extra)
    assert not hasattr(dec, "unknown_legacy_field")


def test_decisionpayload_requires_title() -> None:
    bad = {k: v for k, v in _KNOWN_GOOD_DECISION.items() if k != "title"}
    with pytest.raises(ValidationError):
        DecisionPayload(**bad)


def test_decisionpayload_preserves_valid_related_v2_list() -> None:
    ok = dict(_KNOWN_GOOD_DECISION, related_decisions_v2=["dec-001", "dec-002"])
    dec = DecisionPayload(**ok)
    assert dec.related_decisions_v2 == ["dec-001", "dec-002"]


_VALID_DECISION_RECORD = {
    "id": "dec-072",
    "decision_id": 72,
    "title": "Test Decision",
    "status": "Decided",
    "created_timestamp": "2026-05-13T12:00:00Z",
    "last_updated_timestamp": "2026-05-13T12:00:00Z",
}


class TestDecisionRecord:
    """Tests for the Decision Pydantic model (D6)."""

    def test_valid_matched_pair(self) -> None:
        """Decision accepts matched id/decision_id pair."""
        d = DecisionRecord.model_validate(_VALID_DECISION_RECORD)
        assert d.id == "dec-072"
        assert d.decision_id == 72

    def test_id_regex_valid(self) -> None:
        """dec-NNN format passes validation."""
        d = DecisionRecord.model_validate({**_VALID_DECISION_RECORD, "id": "dec-001", "decision_id": 1})
        assert d.id == "dec-001"

    def test_id_regex_invalid(self) -> None:
        """Non-dec-NNN format raises ValidationError."""
        with pytest.raises(ValidationError):
            DecisionRecord.model_validate({**_VALID_DECISION_RECORD, "id": "rec-001"})

    def test_id_regex_empty(self) -> None:
        """Empty id raises ValidationError."""
        with pytest.raises(ValidationError):
            DecisionRecord.model_validate({**_VALID_DECISION_RECORD, "id": ""})

    def test_dual_write_invariant_mismatch_raises(self) -> None:
        """Mismatched id/decision_id raises ValidationError."""
        bad = {**_VALID_DECISION_RECORD, "id": "dec-073", "decision_id": 72}
        with pytest.raises(ValidationError) as exc_info:
            DecisionRecord.model_validate(bad)
        assert "dual-write invariant" in str(exc_info.value).lower()

    def test_dual_write_invariant_match_passes(self) -> None:
        """Matched id/decision_id passes the validator."""
        d = DecisionRecord.model_validate({**_VALID_DECISION_RECORD, "id": "dec-072", "decision_id": 72})
        assert d.id == "dec-072"
        assert d.decision_id == 72

    def test_no_decision_id_skips_invariant(self) -> None:
        """When decision_id is absent the dual-write invariant is skipped."""
        fields = {k: v for k, v in _VALID_DECISION_RECORD.items() if k != "decision_id"}
        d = DecisionRecord.model_validate(fields)
        assert d.id == "dec-072"
        assert d.decision_id is None

    def test_extra_fields_ignored(self) -> None:
        """Unknown fields are silently dropped (extra=ignore)."""
        d = DecisionRecord.model_validate({**_VALID_DECISION_RECORD, "_rn": 1, "trade_date": "2026-05-13"})
        assert not hasattr(d, "_rn")
        assert not hasattr(d, "trade_date")

    def test_optional_fields_default_none(self) -> None:
        """Optional fields default to None when absent."""
        d = DecisionRecord.model_validate(_VALID_DECISION_RECORD)
        assert d.problem is None
        assert d.decision_text is None
        assert d.context is None
        assert d.decided_date is None
        assert d.related_decisions is None
        assert d.related_decisions_v2 is None

    def test_schema_roundtrip(self) -> None:
        """model_dump / model_validate round-trip preserves all fields."""
        d = DecisionRecord.model_validate(_VALID_DECISION_RECORD)
        dumped = d.model_dump(exclude_none=True)
        d2 = DecisionRecord.model_validate(dumped)
        assert d2.id == d.id
        assert d2.decision_id == d.decision_id
        assert d2.title == d.title

    def test_dec_id_prefix_forbidden_on_rec_id(self) -> None:
        """rec- prefix fails the dec-NNN regex."""
        with pytest.raises(ValidationError):
            DecisionRecord.model_validate({**_VALID_DECISION_RECORD, "id": "rec-072"})

    def test_decisions_jsonl_constant(self, fixture_project: Path) -> None:  # noqa: F811
        """decisions_jsonl() names the runtime root's copy of the cache."""
        assert decisions_jsonl() == fixture_project / "ontheloop" / ".local" / "logs" / ".decisions-index.jsonl"


@pytest.mark.parametrize("model", [DecisionPayload, DecisionRecord])
def test_the_id_rule_and_its_message_are_unchanged(model: type) -> None:
    with pytest.raises(ValidationError, match=r"Decision ID must match \^dec-\\d\+\$: 'decision-027'"):
        model(**dict(_KNOWN_GOOD_DECISION, id="decision-027"))
    assert DecisionRecord.model_fields["id"].description == "Decision ID matching dec-\\d+"
