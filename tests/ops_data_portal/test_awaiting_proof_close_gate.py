"""rec-6732: update_rec refuses to close a rec whose stored row awaits a post-merge proof (closure_gate)."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from typing import Any, Iterator
from unittest.mock import patch

import pytest

from scripts.ops_data_portal import update_rec
from scripts.ops_portal.closing_record_gate import AWAITING_PROOF_TAG, awaits_proof
from scripts.ops_portal.closure_basis import MONITOR_CLEARED, attested_record_for, basis_record_for
from scripts.ops_portal.closure_gate import AwaitingProofRefused, bound_statuses
from tests.fixtures.ops_rec_rows import reader_rec_row

_SHA = "a" * 40


def _row(**overrides: Any) -> dict[str, Any]:
    return reader_rec_row(id="rec-1", **{"tags": [AWAITING_PROOF_TAG], **overrides})


@contextmanager
def _portal(row: dict[str, Any]) -> Iterator[Any]:
    with (
        patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=row),
        patch("scripts.ops_data_portal._ducklake_write", return_value={"ok": True}) as write,
        patch("scripts.ops_data_portal._sync_table"),
    ):
        yield write


def _holds(row: dict[str, Any]) -> dict[str, Any]:
    digest = hashlib.sha256(row["acceptance"].encode("utf-8")).hexdigest()
    return {"rec_id": "rec-1", "sha": _SHA, "acceptance_sha256": digest, "verdict": "holds"}


def _records(row: dict[str, Any]) -> list[tuple[str, dict[str, Any] | None, str | None]]:
    return [
        ("holds", _holds(row), _SHA),
        ("basis", basis_record_for("rec-1", MONITOR_CLEARED), None),
        ("attested", attested_record_for("rec-1", "ok-1", "satisfied"), None),
        ("absent", None, None),
    ]


def test_update_rec_refuses_a_close_before_proof() -> None:
    row = _row()
    with _portal(row) as write:
        with pytest.raises(AwaitingProofRefused, match="PROOF-GATED") as refused:
            update_rec("rec-1", {"status": "closed", "resolution": "r"}, acceptance_verdict=_holds(row), closing_sha=_SHA)
    assert not write.called
    for words in ("rec-1", "post-merge-proof.yaml", "awaiting_proof_tag list", "proof merge", "unbundles"):
        assert words in str(refused.value)


def test_every_record_kind_is_refused() -> None:
    row = _row()
    for status in sorted(bound_statuses()):
        for name, record, sha in _records(row):
            with _portal(row) as write:
                with pytest.raises(AwaitingProofRefused):
                    update_rec("rec-1", {"status": status, "resolution": "r"}, acceptance_verdict=record, closing_sha=sha)
            assert not write.called, (status, name)


def test_dropping_the_tag_in_the_same_write_is_refused() -> None:
    row = _row()
    with _portal(row) as write:
        with pytest.raises(AwaitingProofRefused):
            update_rec(
                "rec-1",
                {"status": "closed", "resolution": "r", "tags": []},
                acceptance_verdict=attested_record_for("rec-1", "ok-1", "satisfied"),
            )
    assert not write.called


def test_other_writes_and_untagged_closes_pass() -> None:
    approval = attested_record_for("rec-1", "ok-1", "satisfied")
    cases: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]] = [
        (_row(), {"tags": [AWAITING_PROOF_TAG, "other"]}, None),
        (_row(), {"priority": "Medium"}, None),
        (_row(), {"status": "failed"}, None),
        (_row(status="closed", resolution="r"), {"status": "closed", "resolution": "r2"}, approval),
        (_row(status="closed", resolution="r"), {"status": "open"}, None),
        (_row(tags=None), {"status": "closed", "resolution": "r"}, approval),
        (_row(tags=["other"]), {"status": "closed", "resolution": "r"}, approval),
    ]
    for row, updates, record in cases:
        with _portal(row) as write:
            assert update_rec("rec-1", updates, acceptance_verdict=record) is True, updates
        assert write.called, updates
    assert not awaits_proof({"tags": None}) and awaits_proof({"tags": [AWAITING_PROOF_TAG]})
# timing trial, never merged
