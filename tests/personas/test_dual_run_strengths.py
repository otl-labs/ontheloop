"""records.strengths and the read-back's strengths key (rec-5994)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml

from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import records, registration

ROOT = Path(__file__).resolve().parents[2]
PERSONA = "plan_critic"
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
ROW = registration.parse_row(REG_TEXT, PERSONA)
VOCAB = records.vocabularies(ROW.disposition)
HEAD = "a" * 40


def _record(subject: str, lane: str, cause: str, kind: str = "actions_only_high", candidate: bool = False) -> records.Record:
    return records.Record(
        persona=PERSONA,
        head_sha=HEAD,
        change_id="7",
        in_session_run_ref=None,
        actions_run_ref=None,
        subject=subject,
        kind=kind,
        erring_lane=lane,
        cause_class=cause,
        deterministic_candidate=candidate,
        check_sketch="",
        disposed_on=date(2026, 12, 3),
        registration_sha256="0" * 64,
    )


def test_strengths_coverage_counts_disposed_of_listed() -> None:
    valid = [_record("S1", "actions_miss", "test_gap", "break", True), _record("S2", "actions_miss", "test_gap")]
    found = [
        {"head_sha": HEAD, "kind": "break", "subject": "S1", "change_id": "7"},
        {"head_sha": HEAD, "kind": "break", "subject": "S3", "change_id": "7"},
        {"head_sha": HEAD, "kind": "actions_only_high", "subject": "S2", "change_id": "7"},
    ]
    out = records.strengths(valid, found, VOCAB)
    assert out["coverage"]["break"] == {"listed": 2, "disposed": 1}
    assert out["coverage"]["actions_only_high"] == {"listed": 1, "disposed": 1}
    assert out["all_records"] == 2 and out["distinct_subjects"] == 2 and out["deterministic_candidates"] == 1
    assert out["kind_by_erring_lane"]["break"]["actions_miss"] == 1


class _Git:
    def __init__(self, files: dict[tuple[str, str], str], added: str) -> None:
        self.files, self.added = files, added

    def __call__(self, *args: str) -> str | None:
        if args[:2] == ("rev-parse", "--is-shallow-repository"):
            return "false\n"
        if args[0] == "show":
            rev, _, path = args[1].partition(":")
            return self.files.get((rev, path))
        if args[0] == "log" and "--diff-filter=A" in args:
            return self.added
        if args[:2] == ("log", "--reverse"):
            return "r1 50\n"
        return None


def test_read_back_prints_erring_lane_by_cause_class() -> None:
    subject = "DRB1-01:scope.x"
    name = records.record_name(HEAD, subject)
    path = f"audits/dual-run/{PERSONA}/{name}"
    body: dict[str, Any] = _record(subject, "in_session_miss", "out_of_reach").model_dump(mode="json")
    git = _Git({(registration.REF, path): yaml.safe_dump(body), ("r1", registration.PATH): REG_TEXT}, f"@100\n{path}\n")
    reg = registration.load_registration(git, PERSONA, text=REG_TEXT)
    out = tool.read_back(git, reg, [], window={}, until=1000.0, main_resets=[], judge_tree=None)
    table = out["strengths"]["erring_lane_by_cause_class"]
    assert table["in_session_miss"]["out_of_reach"] == 1 and table["actions_miss"]["out_of_reach"] == 0
    assert set(table) == set(VOCAB["erring_lane"]) and out["strengths"]["all_records"] == 1
