"""ItemOutcomes: the item_outcomes ledger a pipeline plan carries (docs/contracts/item-outcomes.yaml).

Shape rules only; whether the outcomes list is complete and its numbers true stays plan-critique judgement.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

_ACCEPTED_BY_RE = re.compile(r"^(dec:\d+|rec-\d+)$")
_MEASURED_RE = re.compile(r"^(?:-?\d+(?:\.\d+)?)\s+\S.*\s\d{4}-\d{2}-\d{2}$|^(?:-?\d+(?:\.\d+)?)\s+assumed\s+->\s+\S.*$")
_MIN_REASON_CHARS = 20

OutcomeEnds = Literal["delivered", "red", "named_loss"]
BoundKind = Literal["count", "age"]


class OutcomeBound(BaseModel):
    """A count or an age past which a named run fails; failing_step is the VP step proving it."""

    model_config = ConfigDict(extra="forbid")

    kind: BoundKind
    limit: str = Field(min_length=1)
    failing_step: Annotated[int, Field(strict=True)]

    @model_validator(mode="after")
    def _shape(self) -> OutcomeBound:
        if not self.limit.strip():
            raise ValueError("a bound's limit is non-empty after strip")
        return self


class ItemOutcome(BaseModel):
    """One outcome an in-scope item can end in."""

    model_config = ConfigDict(extra="forbid")

    outcome: str = Field(min_length=1)
    ends: OutcomeEnds
    bound: OutcomeBound | None = None
    accepted_by: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> ItemOutcome:
        if not self.outcome.strip():
            raise ValueError("an outcome name is non-empty after strip")
        if self.ends == "named_loss":
            if (self.bound is None) == (self.accepted_by is None):
                raise ValueError(f"named_loss outcome {self.outcome!r} carries exactly one of bound and accepted_by")
        elif self.bound is not None or self.accepted_by is not None:
            raise ValueError(f"{self.ends} outcome {self.outcome!r} carries neither bound nor accepted_by")
        if self.accepted_by is not None and not _ACCEPTED_BY_RE.match(self.accepted_by):
            raise ValueError(f"accepted_by {self.accepted_by!r} must be dec:N or rec-N")
        return self


class Drain(BaseModel):
    """Arithmetic for an item that must be handled before a deadline; measured strings are shape-checked only."""

    model_config = ConfigDict(extra="forbid")

    arrival_per_day: str = Field(min_length=1)
    capacity_per_pass: str = Field(min_length=1)
    passes_per_day: str = Field(min_length=1)
    deadline: str = Field(min_length=1)
    measured: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> Drain:
        for entry in self.measured:
            if not _MEASURED_RE.match(entry.strip()):
                raise ValueError(f"drain.measured entry {entry!r} must be '<n> <source> <date>' or '<n> assumed -> <check>'")
        return self


class ItemOutcomes(BaseModel):
    """The ledger: pipeline true needs outcomes, denominator and reconcile_step; false needs a reason and nothing else."""

    model_config = ConfigDict(extra="forbid")

    pipeline: StrictBool
    not_pipeline_reason: str | None = None
    outcomes: list[ItemOutcome] = Field(default_factory=list)
    drain: Drain | None = None
    denominator: str | None = None
    reconcile_step: Annotated[int, Field(strict=True)] | None = None

    @model_validator(mode="after")
    def _shape(self) -> ItemOutcomes:
        if self.pipeline:
            if self.not_pipeline_reason is not None:
                raise ValueError("not_pipeline_reason is forbidden when pipeline is true")
            if not self.outcomes:
                raise ValueError("outcomes is required and non-empty when pipeline is true")
            if not (self.denominator and self.denominator.strip()):
                raise ValueError("denominator is required when pipeline is true")
            if self.reconcile_step is None:
                raise ValueError("reconcile_step is required when pipeline is true")
        else:
            if self.not_pipeline_reason is None or len(self.not_pipeline_reason.strip()) < _MIN_REASON_CHARS:
                raise ValueError(
                    f"not_pipeline_reason of at least {_MIN_REASON_CHARS} characters is required when pipeline is false"
                )
            if self.outcomes or self.drain is not None or self.denominator is not None or self.reconcile_step is not None:
                raise ValueError("outcomes, drain, denominator and reconcile_step are forbidden when pipeline is false")
        return self
