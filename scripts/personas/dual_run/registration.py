"""The registration contract docs/contracts/persona-dual-run.yaml, read from origin/main (never the working tree)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from scripts.personas.dual_run import gitio

PATH = "docs/contracts/persona-dual-run.yaml"
N_MIN = 20
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class RegistrationError(RuntimeError):
    """A typed registration failure; the message is one fixed class word."""


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    status_vocabulary: list[str]
    n: int | None
    n_rule: str
    seed_key_sha256: str | None
    lanes: dict[str, str]
    pairing: str
    blocking_severities: list[str]
    nit_severities: list[str]
    match_rule: dict[str, Any]
    break_rule: str
    not_a_break: list[str]
    divergent_high: str
    skip_reasons: list[str]
    skip_reason_meaning: dict[str, str]
    mark_precedence: list[str]
    retry: str
    ceilings: dict[str, float]
    ceilings_rule: str
    validity_min_in_session_revise: int
    variance: dict[str, int]
    variance_note: str
    reset_sources: list[str]
    reset_rule: str
    counting_starts: str
    disposition: dict[str, Any]
    records_epoch: int

    @model_validator(mode="after")
    def _check(self) -> Row:
        if self.status not in self.status_vocabulary:
            raise ValueError("status_unknown")
        if self.status == "counting":
            ok_n = isinstance(self.n, int) and not isinstance(self.n, bool) and self.n >= N_MIN
            if not ok_n or not (isinstance(self.seed_key_sha256, str) and _HEX64.match(self.seed_key_sha256)):
                raise ValueError("counting_requires_n_and_seed_key")
        return self


@dataclass(frozen=True)
class RowVersion:
    commit: str
    epoch: int
    row: dict[str, Any]


@dataclass(frozen=True)
class Registration:
    persona: str
    row: Row
    sha256: str
    versions: tuple[RowVersion, ...]

    @property
    def counting_starts(self) -> int | None:
        """Epoch of the main commit that first set status counting."""
        return next((v.epoch for v in self.versions if v.row.get("status") == "counting"), None)

    @property
    def row_reset_epochs(self) -> list[int]:
        """Epochs of row edits made after n was set (the row itself is a reset source once n is set)."""
        out: list[int] = []
        prev: dict[str, Any] | None = None
        for v in self.versions:
            if prev is not None and prev.get("n") is not None and v.row != prev:
                out.append(v.epoch)
            prev = v.row
        return out

    @property
    def records_epoch_time(self) -> int | None:
        """Epoch of the commit that first carried the current records_epoch (None while it is 0)."""
        if self.row.records_epoch == 0:
            return None
        first = next((v for v in self.versions if v.row.get("records_epoch") == self.row.records_epoch), None)
        return first.epoch if first else None


def _row_of(text: str, persona: str) -> dict[str, Any]:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        raise RegistrationError("registration_invalid") from None
    rows = doc.get("personas") if isinstance(doc, dict) else None
    row = rows.get(persona) if isinstance(rows, dict) else None
    if not isinstance(row, dict):
        raise RegistrationError("registration_invalid")
    return row


def parse_row(text: str, persona: str) -> Row:
    try:
        return Row.model_validate(_row_of(text, persona))
    except ValidationError:
        raise RegistrationError("registration_invalid") from None


def load_registration(git: gitio.Git, persona: str, *, text: str | None = None) -> Registration:
    """Read the registration from origin/main with its row history; a shallow clone is the typed error shallow_clone."""
    try:
        gitio.ensure_full_history(git)
    except gitio.GitError as exc:
        raise RegistrationError(str(exc)) from None
    body = text if text is not None else gitio.show(git, gitio.REF, PATH)
    if body is None:
        raise RegistrationError("registration_absent")
    row = parse_row(body, persona)
    versions: list[RowVersion] = []
    for sha, epoch in gitio.commits(git, [PATH]):
        old = gitio.show(git, sha, PATH)
        if old is None:
            continue
        try:
            versions.append(RowVersion(sha, epoch, _row_of(old, persona)))
        except RegistrationError:
            continue
    return Registration(persona, row, hashlib.sha256(body.encode("utf-8")).hexdigest(), tuple(versions))
