"""Mirror home for src/row_rules/closure_record.py: the closing rule the ops client and the ops writer both evaluate."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from src.row_rules.closure_record import (
    AWAITING_PROOF_TAG,
    CI_RCA_MONITOR_FILE,
    MAX_REF,
    MONITOR_CLEARED,
    STALE_NO_RECURRENCE,
    SYNTHETIC_PROBE,
    SYNTHETIC_PROBE_FINGERPRINT,
    ClosureRefusal,
    closure_refusal,
    is_inactive,
    monitor_closed_prefixes,
    registered_probe_error,
)

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
RESOLVED = frozenset({"closed", "declined", "superseded"})
SHA = "a" * 40
PROBE = "bin/venv-python -m a --assert-x"


def _holds(acceptance: str) -> dict[str, Any]:
    digest = hashlib.sha256(acceptance.encode("utf-8")).hexdigest()
    return {"rec_id": "rec-1", "sha": SHA, "acceptance_sha256": digest, "verdict": "holds"}


def _refusal(stored: dict[str, Any], change: dict[str, Any], record: Any, sha: str | None = None) -> ClosureRefusal | None:
    row = {"status": "open", "acceptance": "true && test", "source": "s", "tags": None, "context_v2_json": None, **stored}
    return closure_refusal(
        row,
        {**row, "status": "closed", **change},
        "rec-1",
        sha,
        record,
        resolved=RESOLVED,
        prefixes_for=lambda source: [PROBE.split()] if source == "s" else [],
        now=NOW,
    )


def test_a_verdict_is_keyed_to_the_stored_acceptance_too() -> None:
    assert _refusal({}, {}, _holds("true && test"), SHA) is None
    for text in ("true", "true && test"):
        assert "holds verdict" in str(_refusal({}, {"acceptance": "true"}, _holds(text), SHA)), text


def test_an_absent_record_is_refused_only_on_a_move() -> None:
    assert "carries no record" in str(_refusal({}, {}, None))
    assert "carries no record" in str(_refusal({"status": "closed"}, {"status": "superseded"}, None))
    assert _refusal({"status": "closed"}, {}, None) is None
    assert _refusal({}, {"status": "failed"}, None) is None


def test_the_stored_row_decides_a_basis() -> None:
    record = {"rec_id": "rec-1", "basis": MONITOR_CLEARED}
    assert _refusal({"acceptance": f"{PROBE} y"}, {}, record) is None
    assert "registered probe" in str(_refusal({}, {"acceptance": PROBE}, record))
    assert "registered probe" in str(_refusal({"acceptance": PROBE, "source": "t"}, {"source": "s"}, record))


@pytest.mark.parametrize("typed", [True, False], ids=["writer-types", "client-types"])
def test_stored_values_read_alike_from_the_writer_and_the_client(typed: bool) -> None:
    """The writer reads a datetime where the client reads the served text; both reach one verdict."""
    record = {"rec_id": "rec-1", "basis": STALE_NO_RECURRENCE}
    for age, lands in ((40, True), (20, False)):
        created = NOW - timedelta(days=age)
        row = {"source": "ci_rca", "created_timestamp": created if typed else created.isoformat()}
        assert (_refusal(row, {}, record) is None) == lands, age
        ctx = json.dumps({"last_seen": (NOW - timedelta(days=1)).isoformat()})
        assert "not inactive" in str(_refusal({**row, "context_v2_json": ctx}, {}, record))


def test_awaiting_proof_is_told_apart_from_every_other_refusal() -> None:
    held = _refusal({"tags": [AWAITING_PROOF_TAG]}, {"tags": []}, _holds("true && test"), SHA)
    assert held is not None and held.awaiting_proof and "PROOF-GATED" in held.reason
    other = _refusal({}, {}, None)
    assert other is not None and not other.awaiting_proof


def test_the_client_and_the_rule_read_context_and_the_verdict_alike() -> None:
    """closure_gate.py keeps its own parser and verdict word, so that a reader of the artifact obligation imports no rule."""
    from scripts.ops_portal import closure_gate
    from src.row_rules import closure_record

    assert closure_record.HOLDS == closure_gate.HOLDS
    for raw in (None, "", "{}", '{"a": 1}', "[1]", "not json", {"a": 1}, {}, 7, ["x"]):
        assert closure_record.parse_context_json(raw) == closure_gate.parse_context_json(raw), raw


ATTESTED = {"rec_id": "rec-1", "attested": "operator_approval", "approval_ref": "cmsg_1", "closure_verdict": "superseded"}


@pytest.mark.parametrize(
    ("stored", "record", "sha", "text"),
    [
        ({}, ATTESTED, None, None),
        ({}, {**ATTESTED, "extra": 1}, None, "carries exactly"),
        ({}, {**ATTESTED, "attested": "a_friend"}, None, "unknown attestation"),
        ({}, {**ATTESTED, "approval_ref": "two words"}, None, "no whitespace"),
        ({}, {**ATTESTED, "approval_ref": "x" * (MAX_REF + 1)}, None, "no whitespace"),
        ({}, {**ATTESTED, "closure_verdict": ""}, None, "names its closure verdict"),
        ({}, {**ATTESTED, "rec_id": "rec-2"}, None, "the record names 'rec-2'"),
        ({}, ATTESTED, SHA, "not commit-bound"),
        ({}, {"rec_id": "rec-1", "basis": MONITOR_CLEARED, "extra": 1}, None, "exactly rec_id and basis"),
        ({}, {"rec_id": "rec-1", "basis": "guess"}, None, "unknown basis"),
        ({}, {"rec_id": "rec-1", "basis": SYNTHETIC_PROBE}, None, "not ci_rca"),
        ({"source": "ci_rca"}, {"rec_id": "rec-1", "basis": SYNTHETIC_PROBE}, None, "fingerprint"),
        (
            {"source": "ci_rca", "context_v2_json": json.dumps({"fingerprint": SYNTHETIC_PROBE_FINGERPRINT})},
            {"rec_id": "rec-1", "basis": SYNTHETIC_PROBE},
            None,
            None,
        ),
        ({}, "closed by hand", None, "holds verdict"),
    ],
)
def test_every_record_kind_is_judged(stored: dict[str, Any], record: Any, sha: str | None, text: str | None) -> None:
    refusal = _refusal(stored, {}, record, sha)
    assert refusal is None if text is None else text in str(refusal)


def test_a_basis_licenses_only_a_close_and_ci_rca_needs_the_monitors_file() -> None:
    record = {"rec_id": "rec-1", "basis": MONITOR_CLEARED}
    assert "licenses only a close" in str(_refusal({}, {"status": "failed"}, record))
    for file, lands in ((CI_RCA_MONITOR_FILE, True), ("scripts/other.py", False)):
        row = {"status": "open", "acceptance": PROBE, "source": "ci_rca", "file": file}
        refusal = closure_refusal(
            row, {**row, "status": "closed"}, "rec-1", None, record, resolved=RESOLVED, prefixes_for=lambda _: [PROBE.split()]
        )
        assert (refusal is None) == lands, file


@pytest.mark.parametrize(
    ("probe", "reason"),
    [
        (PROBE, None),
        (7, "not a string"),
        ("  ", "empty"),
        ("a --assert-x && b", "one command segment"),
        ("a 'unbalanced --assert-x", "one command segment"),
        ("; a | b ;", "one command segment"),
        ("a -m b", "no --assert-"),
    ],
)
def test_a_probe_is_one_command_that_asserts(probe: object, reason: str | None) -> None:
    error = registered_probe_error(probe)
    assert error is None if reason is None else reason in str(error)


def test_a_monitor_closes_only_the_probes_its_entry_names() -> None:
    entry = {"canonical_id": "s", "acceptance_probes": [PROBE, "c -m d --assert-y", 7]}
    assert (
        monitor_closed_prefixes(entry)
        == monitor_closed_prefixes({"canonical_id": "s", "monitor_closes": ["--assert-x"]})
        == []
    )
    items = ["--assert-x --for z", "--assert-missing", " ", None]
    assert monitor_closed_prefixes({**entry, "monitor_closes": items}) == [[*PROBE.split(), "--for", "z"]]


def test_a_row_with_no_readable_time_is_not_inactive() -> None:
    old = (NOW - timedelta(days=90)).replace(tzinfo=None).isoformat()
    assert is_inactive({}, old, now=NOW) and is_inactive({}, f"{old}Z")
    assert not is_inactive({}, "", now=NOW) and not is_inactive({"last_seen": "yesterday"}, old, now=NOW)
