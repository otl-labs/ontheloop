"""Disposition records under audits/dual-run/<persona>/, read from origin/main with tamper evidence."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from scripts.personas.dual_run import registration

ROOT_DIR = "audits/dual-run"
DEFAULT_VOCABULARIES: dict[str, list[str]] = {
    "kind": ["break", "divergent_high", "actions_only_high", "under_graded", "unstable"],
    "erring_lane": [
        "actions_miss",
        "actions_false_alarm",
        "in_session_miss",
        "in_session_false_alarm",
        "both_defensible",
        "unstable",
        "subject_mismatch",
    ],
    "cause_class": ["out_of_reach", "severity_grading", "repo_rule_knowledge", "plan_conformance", "test_gap", "wrong_anchor"],
}
SKETCH_MAX = 200


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persona: str
    head_sha: str
    change_id: str
    in_session_run_ref: str | None
    actions_run_ref: str | None
    subject: str
    kind: str
    erring_lane: str
    cause_class: str
    deterministic_candidate: bool
    check_sketch: str
    disposed_on: date
    registration_sha256: str

    @field_validator("check_sketch")
    @classmethod
    def _short(cls, value: str) -> str:
        if len(value) > SKETCH_MAX:
            raise ValueError("check_sketch_too_long")
        return value


def vocabularies(disposition: dict[str, Any] | None) -> dict[str, list[str]]:
    """The row's disposition vocabularies (kind, erring_lane, cause_class); the code_reviewer lists when no row is given."""
    if disposition is None:
        return DEFAULT_VOCABULARIES
    return {k: [str(v) for v in disposition.get(k, [])] for k in DEFAULT_VOCABULARIES}


def in_vocabulary(record: Record, vocab: dict[str, list[str]]) -> bool:
    return all(getattr(record, key) in values for key, values in vocab.items())


def record_name(head_sha: str, subject: str) -> str:
    return f"{head_sha[:12]}-{hashlib.sha256(subject.encode('utf-8')).hexdigest()[:12]}.yaml"


@dataclass
class Records:
    valid: list[Record] = field(default_factory=list)
    names: set[str] = field(default_factory=set)
    invalid: list[str] = field(default_factory=list)
    tampered: list[str] = field(default_factory=list)


def _directory(persona: str) -> str:
    return f"{ROOT_DIR}/{persona}/"


def load_records(
    git: registration.Git,
    persona: str,
    *,
    until: float,
    epoch_time: float | None = None,
    disposition: dict[str, Any] | None = None,
) -> Records:
    """Records on main; a commit that modified or deleted one before *until* (after the epoch commit) is listed as tampered."""
    out = Records()
    vocab = vocabularies(disposition)
    directory = _directory(persona)
    touched = git("log", "--diff-filter=MDR", "--format=%H %ct", registration.REF, "--", directory)
    for line in (touched or "").splitlines():
        sha, _, stamp = line.partition(" ")
        if stamp.isdigit() and float(stamp) <= until and (epoch_time is None or float(stamp) > epoch_time):
            out.tampered.append(sha)
    added = git("log", "--reverse", "--diff-filter=A", "--name-only", "--format=@%ct", registration.REF, "--", directory) or ""
    when = 0.0
    for line in added.splitlines():
        if line.startswith("@"):
            when = float(line[1:] or 0)
            continue
        if not line.endswith(".yaml") or (epoch_time is not None and when <= epoch_time):
            continue
        text = registration.show(git, registration.REF, line)
        if text is None:
            continue
        try:
            record = Record.model_validate(yaml.safe_load(text))
        except (ValidationError, yaml.YAMLError):
            out.invalid.append(line.rsplit("/", 1)[-1])
            continue
        if line.rsplit("/", 1)[-1] != record_name(record.head_sha, record.subject) or not in_vocabulary(record, vocab):
            out.invalid.append(line.rsplit("/", 1)[-1])
            continue
        out.valid.append(record)
        out.names.add(line.rsplit("/", 1)[-1])
    return out


def strengths(valid: list[Record], found: list[dict[str, str]], vocab: dict[str, list[str]]) -> dict[str, Any]:
    """Disposed disagreements by erring_lane and cause_class, kind and coverage: what the records say each lane is weak at."""
    lanes, causes = vocab["erring_lane"], vocab["cause_class"]
    by_cause: dict[str, dict[str, int]] = {lane: dict.fromkeys(causes, 0) for lane in lanes}
    by_kind: dict[str, dict[str, int]] = {kind: dict.fromkeys(lanes, 0) for kind in vocab["kind"]}
    for rec in valid:
        by_cause.setdefault(rec.erring_lane, dict.fromkeys(causes, 0))
        by_cause[rec.erring_lane][rec.cause_class] = by_cause[rec.erring_lane].get(rec.cause_class, 0) + 1
        by_kind.setdefault(rec.kind, dict.fromkeys(lanes, 0))
        by_kind[rec.kind][rec.erring_lane] = by_kind[rec.kind].get(rec.erring_lane, 0) + 1
    disposed = {record_name(r.head_sha, r.subject) for r in valid}
    coverage: dict[str, dict[str, int]] = {kind: {"listed": 0, "disposed": 0} for kind in vocab["kind"]}
    for item in found:
        cell = coverage.setdefault(item["kind"], {"listed": 0, "disposed": 0})
        cell["listed"] += 1
        cell["disposed"] += record_name(item["head_sha"], item["subject"]) in disposed
    return {
        "erring_lane_by_cause_class": by_cause,
        "kind_by_erring_lane": by_kind,
        "coverage": coverage,
        "distinct_subjects": len({(r.change_id, r.subject) for r in valid}),
        "deterministic_candidates": sum(r.deterministic_candidate for r in valid),
        "all_records": len(valid),
    }
