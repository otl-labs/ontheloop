"""The registration contract, read from origin/main (never the working tree), and the tool's read-only git access."""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

REF = "origin/main"
Git = Callable[..., str | None]


class GitError(RuntimeError):
    """A typed git failure; the message is one fixed class word."""


def make_git(root: Path) -> Git:
    def git(*args: str) -> str | None:
        done = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
        )
        return done.stdout if done.returncode == 0 else None

    return git


def show(git: Git, rev: str, path: str) -> str | None:
    return git("show", f"{rev}:{path}")


def commits(git: Git, paths: list[str], ref: str = REF) -> list[tuple[str, int]]:
    """(sha, committer epoch) of the commits on ref touching any path, oldest first."""
    out = git("log", "--reverse", "--format=%H %ct", ref, "--", *paths)
    if out is None:
        raise GitError("git_log_failed")
    rows = []
    for line in out.splitlines():
        sha, _, stamp = line.partition(" ")
        if sha and stamp.isdigit():
            rows.append((sha, int(stamp)))
    return rows


def tree_hash(git: Git, rev: str, path: str) -> str | None:
    out = git("rev-parse", f"{rev}:{path}")
    return out.strip() if out else None


def ensure_full_history(git: Git) -> None:
    if (git("rev-parse", "--is-shallow-repository") or "").strip() == "true":
        raise GitError("shallow_clone")


PATH = "docs/contracts/persona-dual-run.yaml"
N_MIN = 20
NORMALISERS = ("decision_anchor", "plan_row")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class RegistrationError(RuntimeError):
    """A typed registration failure; the message is one fixed class word."""


Severity = str | dict[str, str]


class Verdicts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blocking: list[str]
    clear: list[str]


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    heading: str


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    status_vocabulary: list[str]
    n: int | None
    n_rule: str
    seed_key_sha256: str | None
    lanes: dict[str, str]
    pairing: str
    unit: Literal["code_pr", "plan_pr"] = "code_pr"
    subject_key: str = "head"
    verdicts: Verdicts = Verdicts(blocking=["REVISE"], clear=["PROCEED"])
    blocking_severities: list[Severity]
    nit_severities: list[Severity]
    tracked_severities: list[Severity] = []
    alignment_severities: list[Severity] = []
    match_rule: dict[str, Any]
    post_series_heads: Literal["skip"] | None = None
    seed_requirement: dict[str, str] = {"key": "seed_key_sha256"}
    reference_protocol: list[Section] = []
    watched_paths: list[str] = []
    break_rule: str
    not_a_break: list[str]
    divergent_high: str
    skip_reasons: list[str]
    skip_reason_meaning: dict[str, str]
    uncounted_reasons: list[str]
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

    def _seed_ok(self) -> bool:
        waiver = self.seed_requirement.get("waiver")
        if waiver is not None:
            return bool(waiver.strip())
        field = self.seed_requirement.get("key")
        value = getattr(self, field, None) if field == "seed_key_sha256" else None
        return isinstance(value, str) and bool(_HEX64.match(value))

    @model_validator(mode="after")
    def _check(self) -> Row:
        if self.status not in self.status_vocabulary:
            raise ValueError("status_unknown")
        if self.match_rule.get("kind") == "anchor" and self.match_rule.get("normaliser") not in NORMALISERS:
            raise ValueError("normaliser_unknown")
        if (
            self.match_rule.get("kind", "file_line") == "file_line"
            and self.match_rule.get("file_level", "same_file") != "same_file"
        ):
            raise ValueError("match_rule_unknown")
        if self.status == "counting":
            ok_n = isinstance(self.n, int) and not isinstance(self.n, bool) and self.n >= N_MIN
            if not ok_n or not self._seed_ok():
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


def load_registration(git: Git, persona: str, *, text: str | None = None) -> Registration:
    """Read the registration from origin/main with its row history; a shallow clone is the typed error shallow_clone."""
    try:
        ensure_full_history(git)
    except GitError as exc:
        raise RegistrationError(str(exc)) from None
    body = text if text is not None else show(git, REF, PATH)
    if body is None:
        raise RegistrationError("registration_absent")
    row = parse_row(body, persona)
    versions: list[RowVersion] = []
    for sha, epoch in commits(git, [PATH]):
        old = show(git, sha, PATH)
        if old is None:
            continue
        try:
            versions.append(RowVersion(sha, epoch, _row_of(old, persona)))
        except RegistrationError:
            continue
    return Registration(persona, row, hashlib.sha256(body.encode("utf-8")).hexdigest(), tuple(versions))
