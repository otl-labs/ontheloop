"""Canonical recommendation models: write-side RecPayload and read-side RecRecord (T0.12, CD.12).

Mirrors ops.yaml::tables.ops_recommendations write-time + enforced fields.
DqXxx markers document DQ intent; Pydantic Literal/field_validator enforce at runtime.

RecRecord is the read-side counterpart (extra="ignore", Optional fields) for rows read back
from the warehouse -- do not conflate the two.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.schemas.annotations import DqAcceptedValues, DqNotNull

_REC_ID_RE = re.compile(r"^(rec|agent|test)-\d+$")


class RecPayload(BaseModel):
    """Write-side canonical recommendation payload with Annotated DQ metadata."""

    model_config = ConfigDict(extra="ignore")

    id: Annotated[str, DqNotNull(exclude_before="2026-05-01")]
    title: Annotated[str, DqNotNull(write_time=True, exclude_before="2026-05-01")]
    source: Annotated[str, DqNotNull(write_time=True, exclude_before="2026-05-01")]
    effort: Annotated[
        Literal["XS", "S", "M", "L", "XL"],
        DqNotNull(write_time=True, exclude_before="2026-05-01"),
        DqAcceptedValues(values=("XS", "S", "M", "L", "XL")),
    ]
    priority: Annotated[
        Literal["Critical", "High", "Medium", "Low"],
        DqNotNull(write_time=True, exclude_before="2026-05-01"),
        DqAcceptedValues(values=("Critical", "High", "Medium", "Low")),
    ]
    status: Annotated[
        Literal["open", "closed", "failed", "declined", "superseded"],
        DqNotNull(write_time=True),
        DqAcceptedValues(values=("open", "closed", "failed", "declined", "superseded")),
    ]
    automatable: Annotated[bool, DqNotNull(write_time=True)]
    file: Annotated[str, DqNotNull(write_time=True, exclude_before="2026-05-01")]
    context: Annotated[str, DqNotNull(write_time=True, exclude_before="2026-05-01")]
    acceptance: Annotated[str, DqNotNull(write_time=True, exclude_before="2026-05-01")]
    risk: Annotated[
        Literal["low", "medium", "high"],
        DqNotNull(write_time=True),
        DqAcceptedValues(values=("low", "medium", "high")),
    ]
    created_timestamp: Annotated[str, DqNotNull(exclude_before="2026-05-01")]
    last_updated_timestamp: str

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        val = str(v).strip()
        if not _REC_ID_RE.match(val):
            raise ValueError(f"RecPayload id must match (rec|agent|test)-\\d+: {val!r}")
        return val


class RecRecord(BaseModel):
    """Read-side Pydantic v2 model for recommendation rows.

    Enforces canonical IDs (rec-, agent-, test-). Unknown fields (including
    Decision-56-deprecated columns that still appear in legacy warehouse rows) are
    silently ignored so backward-compat reads do not fail.
    """

    id: str = Field(..., description="Recommendation ID matching rec-\\d+, agent-\\d+ or test-\\d+")
    title: Optional[str] = Field(None, description="Concise title")
    source: Optional[str] = Field(None, description="Origin: executor-supervision, code-review, planning, brainstorm")
    effort: Optional[str] = Field(None, description="Effort estimation (XS, S, M, L, XL)")
    priority: Optional[str] = Field(None, description="Priority level (Critical, High, Medium, Low)")
    status: Literal["open", "closed", "failed", "declined", "superseded"] = Field(
        ..., description="Lifecycle state; portal-enforced domain"
    )
    automatable: Optional[bool] = Field(None, description="Can the executor handle this?")
    risk: Optional[str] = Field(None, description="Risk level: low, medium, or high (portal-derived from file + effort)")
    file: Optional[str] = Field(None, description="Primary target file")
    context: Optional[str] = Field(None, description="Why this rec exists")
    acceptance: Optional[str] = Field(None, description="Shell command that returns 0 on success")
    verification: Optional[str] = Field(None, description="Behavioural shell command for end-to-end proof")
    verification_tier: Optional[str] = Field(None, description="V1=static, V2=unit, V3=integration")
    dependencies: Optional[list[str]] = Field(None, description="Array of blocking rec IDs")
    tags: Optional[list[str]] = Field(None, description="Categorisation tags")
    resolution: Optional[str] = Field(None, description="Why declined/superseded")
    execution_result: Optional[str] = Field(None, description="success|failure|manual|already_implemented|compound")
    execution_date: Optional[str] = Field(None, description="ISO-8601 execution date")
    execution_branch: Optional[str] = Field(None, description="Branch used for execution")
    execution_pr_url: Optional[str] = Field(None, description="URL of the created PR")
    execution_steps: Optional[int] = Field(None, description="Number of execution steps")

    # SCD2 timestamps managed by OpsWriter; row deduplication is view-only and must not appear in base table writes.
    created_timestamp: Optional[str] = Field(None, description="SCD2 creation timestamp")
    last_updated_timestamp: Optional[str] = Field(None, description="SCD2 update timestamp")

    # extra='ignore': silently drops Decision-56-deprecated fields (date, failure_step, failure_reason,
    # execution_steps_attempted, execution_steps_total, ingested_at, rn, trade_date) from legacy rows.
    model_config = ConfigDict(extra="ignore")

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        """Ensure ID starts with rec-, agent-, or test- prefix. dec- is forbidden."""
        if not v:
            raise ValueError("ID cannot be empty")
        val = str(v).strip()
        if not (val.startswith(("rec-", "agent-", "test-"))):
            raise ValueError(f"Invalid ID prefix: {val}. Must be rec-, agent-, or test-.")
        return val
