"""The writer checks a closing record against the row it read (src/lambdas/ducklake_writer/closure_record_gate.py)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import src.lambdas.ducklake_writer.handler as h
from scripts.ops_portal.closure_basis import MONITOR_CLEARED, attested_record_for, basis_record_for, basis_refusal
from scripts.ops_portal.rec_write_guidance import load_source_registry
from src.common import ducklake_runtime as rt
from src.common.ducklake_scd2_schema import load_field_semantics
from src.lambdas.ducklake_writer.closure_record_gate import PROBE_ID_PREFIX, _prefixes
from src.row_rules.closure_record import AWAITING_PROOF_TAG, STORED_COLUMNS
from tests.fixtures.ducklake_fakes import FakeCon, ops_rec_record

pytestmark = pytest.mark.unit

SHA = "a" * 40
RESOLVED = ("closed", "declined", "superseded")


def _stored(**overrides: Any) -> dict[str, Any]:
    """The row as DuckDB serves it: a datetime, a list, and a JSON string."""
    created = datetime.now(timezone.utc) - timedelta(days=90)
    return {**ops_rec_record(), "status": "open", "created_timestamp": created, "tags": [], **overrides}


def _holds(acceptance: str, rec_id: str = "rec-1") -> dict[str, Any]:
    digest = hashlib.sha256(acceptance.encode("utf-8")).hexdigest()
    return {"rec_id": rec_id, "sha": SHA, "acceptance_sha256": digest, "verdict": "holds"}


def _send(monkeypatch, stored: dict[str, Any] | None, action: str = "update_ops", **event: Any) -> tuple[int, dict, FakeCon]:
    """One request through the entrypoint, over a stored row; returns the status, the body and the connection."""
    con = FakeCon(created_lookup=[stored] if stored else [])
    monkeypatch.setattr(h, "_open_writer_connection", lambda: con)
    monkeypatch.setattr(rt, "make_metric_sink", lambda: None)
    rt.reset_warm_connection()
    record = ops_rec_record(**event.pop("record", {}))
    answer = h.handler({"action": action, "table": "ops_recommendations", "record": record, **event})
    rt.reset_warm_connection()
    return answer["statusCode"], json.loads(answer["body"]), con


def _merged(con: FakeCon) -> bool:
    return any(sql.startswith("MERGE INTO") for sql, _ in con.executed)


def test_update_into_bound_status_without_a_record_is_refused(monkeypatch) -> None:
    for action in ("update_ops", "write_ops"):
        for status in RESOLVED:
            code, body, con = _send(monkeypatch, _stored(), action, record={"status": status})
            assert (code, body["error_type"], body["awaiting_proof"]) == (422, "closure_record", False), (action, status)
            assert "rec-1" in body["error"] and "carries no record" in body["error"]
            assert not _merged(con) and con.executed[-1][0] == "ROLLBACK"
            assert sum(sql == "BEGIN TRANSACTION" for sql, _ in con.executed) == 1


def test_a_record_that_holds_against_the_stored_row_lands(monkeypatch) -> None:
    acceptance = ops_rec_record()["acceptance"]
    closed = {"status": "closed"}
    for fields in (
        {"closure_record": _holds(acceptance), "closing_sha": SHA},
        {"closure_record": attested_record_for("rec-1", "ok-1", "satisfied"), "closing_sha": None},
    ):
        code, _, con = _send(monkeypatch, _stored(), record=closed, **fields)
        assert code == 200 and _merged(con)
        reads = [sql for sql, _ in con.executed if sql.startswith("SELECT created_timestamp")]
        assert len(reads) == 1 and all(column in reads[0] for column in STORED_COLUMNS)


def test_the_stored_row_decides_not_the_write(monkeypatch) -> None:
    acceptance = ops_rec_record()["acceptance"]
    supplied: dict[str, Any] = {"closure_record": _holds(acceptance), "closing_sha": SHA}
    changed = _stored(acceptance="another check that the reader never served")
    assert _send(monkeypatch, changed, record={"status": "closed"}, **supplied)[0] == 422
    assert _send(monkeypatch, _stored(), record={"status": "closed"}, **{**supplied, "closing_sha": "b" * 40})[0] == 422
    held = _stored(tags=[AWAITING_PROOF_TAG])
    code, body, _ = _send(monkeypatch, held, record={"status": "closed", "tags": []}, **supplied)
    assert (code, body["awaiting_proof"]) == (422, True)


def test_every_monitor_closed_probe_closes_in_the_writer(monkeypatch) -> None:
    """The projection and the registry give the client and the writer one answer for each source."""
    listed = load_field_semantics()["ops_tables"]["ops_recommendations"]["monitor_closed_probes"]
    assert listed and set(listed) == {e["canonical_id"] for e in load_source_registry() if "monitor_closes" in e}
    record = basis_record_for("rec-1", MONITOR_CLEARED)
    for source, commands in listed.items():
        assert len(_prefixes("ops_recommendations", source)) == len(commands)
        for command in commands:
            fields = {"source": source, "acceptance": f"{command} x", "file": "scripts/ci_rca/dedup.py"}
            assert basis_refusal(MONITOR_CLEARED, fields, {}) is None, source
            code, body, _ = _send(monkeypatch, _stored(**fields), record={**fields, "status": "closed"}, closure_record=record)
            assert code == 200, body
    code, body, _ = _send(monkeypatch, _stored(), record={"status": "closed"}, closure_record=record)
    assert code == 422 and "registered probe" in body["error"]


def test_a_replayed_close_lands_again(monkeypatch) -> None:
    """update_ops is resent when its answer is lost, so a record must still hold against the row its first try wrote."""
    acceptance = ops_rec_record()["acceptance"]
    stored = _stored(status="closed", context_v2_json=json.dumps({"fixed_by_sha": SHA}))
    supplied: dict[str, Any] = {"closure_record": _holds(acceptance), "closing_sha": SHA}
    assert _send(monkeypatch, stored, record={"status": "closed"}, **supplied)[0] == 200


def test_writes_that_end_no_work_item_are_untouched(monkeypatch) -> None:
    for stored, action, status in (
        (_stored(), "update_ops", "open"),
        (_stored(), "update_ops", "failed"),
        (_stored(status="closed"), "update_ops", "closed"),
        (None, "write_ops", "closed"),
    ):
        code, body, con = _send(monkeypatch, stored, action, record={"status": status})
        assert code == 200 and _merged(con), body
    reads = [sql for sql, _ in _send(monkeypatch, _stored())[2].executed if sql.startswith("SELECT created_timestamp")]
    assert "context_v2_json" not in reads[0]


def test_a_probe_row_needs_no_record_but_a_supplied_one_is_checked(monkeypatch) -> None:
    key = f"{PROBE_ID_PREFIX}rr-1"
    closed = {"id": key, "status": "closed"}
    assert _send(monkeypatch, _stored(id=key), record=closed)[0] == 200
    bad = basis_record_for(key, MONITOR_CLEARED)
    code, body, con = _send(monkeypatch, _stored(id=key), record=closed, closure_record=bad)
    assert (code, body["error_type"]) == (422, "closure_record") and not _merged(con)


def test_a_supplied_record_of_the_wrong_shape_is_refused_not_an_error(monkeypatch) -> None:
    for record in ("holds", ["x"], {}, {"basis": ["x"], "rec_id": "rec-1"}, {"attested": 7, "rec_id": "rec-1"}, 0):
        code, body, _ = _send(monkeypatch, _stored(), record={"status": "closed"}, closure_record=record)
        assert (code, body["error_type"]) == (422, "closure_record"), record
    for status in (["closed"], {"closed": 1}):
        for action in ("update_ops", "write_ops"):
            for fields in ({}, {"closure_record": {}}):
                code, body, con = _send(monkeypatch, _stored(), action, record={"status": status}, **fields)
                assert (code, body["error_type"], _merged(con)) == (422, "schema_gate", False), (status, action, fields)


def test_a_table_without_resolved_statuses_is_never_bound() -> None:
    from src.lambdas.ducklake_writer.closure_record_gate import write_scd2_guard

    assert write_scd2_guard("ops_decisions", {"id": "dec-1", "status": "closed"}, {"closure_record": {}}) == {}
