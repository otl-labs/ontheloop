"""Canonical decision models: write-side DecisionPayload and read-side DecisionRecord (T0.12, CD.12).

Mirrors ops.yaml::tables.ops_decisions. Most fields have enforced: false because
the decisions table is in a multi-phase normalisation migration; markers document
the intended final-state DQ discipline.

DecisionRecord is the read-side counterpart for rows read back from the warehouse.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.decision_id import DEC_ID_TEXT
from src.schemas.annotations import DqAcceptedValues, DqNotNull

_DECISION_ID_RE = re.compile(rf"^{DEC_ID_TEXT}$")


class DecisionPayload(BaseModel):
    """Write-side canonical decision payload with Annotated DQ metadata."""

    model_config = ConfigDict(extra="ignore")

    id: Annotated[str, DqNotNull(enforced=False)]
    decision_id: Annotated[int | None, DqNotNull(enforced=False)] = None
    title: Annotated[str, DqNotNull()]
    status: Annotated[
        str,
        DqNotNull(),
        DqAcceptedValues(values=("Decided", "Superseded", "Open"), enforced=False),
    ]
    problem: str | None = None
    decision_text: str | None = None
    context: str | None = None
    decided_date: str | None = None
    related_decisions: list[int] | None = None
    related_decisions_v2: list[str] | None = None
    # DAF-01 parity backstop (PLAN-daf-etl-parity-fidelity, Decision 134 cl.4) plus intent
    # (PLAN-dcg-intent-capture, Decision 151, audit finding DCG-06). Plain `str | None` -- NEVER
    # Annotated[...]/DqNotNull/any Dq* marker: validate_pydantic_yaml_drift walks this model's
    # Annotated fields against config/agent/data_quality/ops.yaml, and a Dq-wrapped field here
    # would demand matching ops.yaml blocks out of scope. The DQ intent for these fields lives in
    # config/agent/data_quality/decisions/ops_decisions.yaml instead (Phase-2 deferral pattern).
    raw_block: str | None = None
    reversal_conditions: str | None = None
    superseded_by: str | None = None
    content_hash: str | None = None
    intent: str | None = None
    created_timestamp: str
    last_updated_timestamp: str

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        val = str(v).strip()
        if not _DECISION_ID_RE.match(val):
            raise ValueError(f"Decision ID must match {_DECISION_ID_RE.pattern}: {val!r}")
        return val

    @field_validator("related_decisions_v2", mode="before")
    @classmethod
    def _coerce_related_v2(cls, v: Any) -> list[str] | None:
        if v == "" or v is None:
            return None
        return v

    @model_validator(mode="after")
    def validate_dual_write(self) -> "DecisionPayload":
        if self.id is not None and self.decision_id is not None:
            expected = int(self.id.split("-")[1])
            if expected != self.decision_id:
                raise ValueError(
                    f"Dual-write invariant violated: id={self.id!r} implies decision_id={expected}, "
                    f"but got decision_id={self.decision_id}"
                )
        return self


class DecisionRecord(BaseModel):
    """Read-side Pydantic v2 model for ops_decisions rows.

    Dual-write invariant: when both id and decision_id are present,
    int(id.split('-')[1]) must equal decision_id. A mismatch raises
    ValidationError -- Phase 6 column drop depends on this holding for every row.
    """

    id: str = Field(..., description=f"Decision ID matching {DEC_ID_TEXT}")
    title: str
    status: str
    created_timestamp: str
    last_updated_timestamp: str
    problem: Optional[str] = None
    decision_text: Optional[str] = None
    context: Optional[str] = None
    decided_date: Optional[str] = None
    related_decisions: Optional[list[int]] = None
    related_decisions_v2: Optional[list[str]] = None
    decision_id: Optional[int] = None
    # DAF-01 parity backstop (PLAN-daf-etl-parity-fidelity, Decision 134 cl.4) plus intent
    # (PLAN-dcg-intent-capture, Decision 151, audit finding DCG-06). Plain Optional[str] --
    # NEVER Annotated[...]/DqNotNull/any Dq* marker; hand-synced counterpart of
    # DecisionPayload's same fields above (see its comment for the drift-check rationale).
    raw_block: Optional[str] = None
    reversal_conditions: Optional[str] = None
    superseded_by: Optional[str] = None
    content_hash: Optional[str] = None
    intent: Optional[str] = None

    model_config = ConfigDict(extra="ignore")

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not _DECISION_ID_RE.match(v):
            raise ValueError(f"Decision ID must match {_DECISION_ID_RE.pattern}: {v!r}")
        return v

    @model_validator(mode="after")
    def validate_dual_write(self) -> "DecisionRecord":
        if self.id is not None and self.decision_id is not None:
            expected = int(self.id.split("-")[1])
            if expected != self.decision_id:
                raise ValueError(
                    f"Dual-write invariant violated: id={self.id!r} implies decision_id={expected}, "
                    f"but got decision_id={self.decision_id}"
                )
        return self
