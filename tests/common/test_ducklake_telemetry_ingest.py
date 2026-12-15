"""Mirror test for src/common/ducklake_telemetry_ingest.py: the staged-object core, pure over bytes (rec-6084; D304)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from src.common import ducklake_telemetry_ingest as core
from src.common.ducklake_telemetry_txn import TelemetryRequestError
from src.row_rules import rules as row_rules
from src.row_rules.rules import RowRuleError, check_content_integrity
from src.sensitive_values import PROFILES
from src.telemetry.gate import GateError, GrainConflictError
from tests.fixtures.telemetry_append_fakes import transcript_row
from tests.fixtures.turn_capture_ducklake import load_specs

RUN, ATTEMPT, JOB = "12345678901", 1, "run"
TENANT, PROJECT = "01ARZ3NDEKTSV4RRFFQ69G5FAV", "01BX5ZZKBKACTAV9WEVGEMMVRY"
NOW = datetime(2026, 1, 1, 12, 0, 30, tzinfo=timezone.utc)
SPEC = load_specs()["telemetry_transcripts"]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def row(index: int, content: str = "hello", **over: Any) -> dict[str, Any]:
    fields = {
        "producer": "litellm",
        "session_ref": f"litellm:gha:{RUN}/{ATTEMPT}/{JOB}/{index % 3}",
        "external_ref": f"t#{index}",
        "entity_ref": f"t#{index}",
        "content": content,
        "content_sha256": sha(content),
        "content_bytes": len(content.encode("utf-8")),
    }
    return transcript_row(**{**fields, **over})


def doc(rows: list[dict[str, Any]], **over: Any) -> bytes:
    body = {
        "producer": "litellm",
        "producer_version": "litellm-2",
        "parser_version": 2,
        "batches": [{"table": "telemetry_transcripts", "rows": rows}],
        "diagnostics": {"events": len(rows), "bad key": 1, "text": "x", "flag": True},
    }
    return json.dumps({**body, **over}).encode("utf-8")


def prepare(body: bytes, profile: str = "write_time") -> core.StagedPlan:
    return core.prepare_staged(
        body,
        run_id=RUN,
        run_attempt=ATTEMPT,
        job=JOB,
        spec=SPEC,
        mask_profile=profile,
        tenant_id=TENANT,
        project_id=PROJECT,
        now=NOW,
    )


def refusal(body: bytes, **kwargs: Any) -> dict[str, Any]:
    with pytest.raises(TelemetryRequestError) as raised:
        prepare(body, **kwargs)
    assert (raised.value.status, raised.value.error_type) == (422, "staged_invalid")
    return raised.value.fields


def test_inline_rows_pass_and_diagnostics_keep_only_int_counts() -> None:
    plan = prepare(doc([row(0), row(1, "world")]))
    assert (plan.object_rows, plan.spilled, plan.omitted_oversize, len(plan.chunks), plan.spills) == (2, 0, 0, 1, [])
    assert plan.diagnostics == {"events": 2}


def test_envelope_and_producer_reasons() -> None:
    assert refusal(b"{")["reason"] == "envelope"
    assert refusal(b"[]")["reason"] == "envelope"
    assert refusal(doc([row(0)], extra=1))["reason"] == "envelope"
    assert refusal(doc([row(0)], batches=[]))["reason"] == "envelope"
    assert refusal(doc([row(0)], batches=[{"table": "telemetry_agents", "rows": [row(0)]}]))["reason"] == "envelope"
    assert refusal(doc([]))["reason"] == "envelope"
    assert refusal(doc(["x"]))["reason"] == "envelope"  # type: ignore[list-item]
    assert refusal(doc([row(0)], producer="claude_code"))["reason"] == "producer"
    assert refusal(doc([row(0, producer="claude_code")]))["reason"] == "producer"


def test_payload_identity_carries_the_row_and_rule_not_the_value() -> None:
    fields = refusal(doc([row(0), row(1, content_sha256="0" * 64)]))
    assert fields["reason"] == "payload_identity" and fields["row"] == 1 and fields["column"] == "content"
    assert refusal(doc([{**row(0), "content": 5}]))["reason"] == "payload_identity"  # type: ignore[arg-type]
    assert refusal(doc([{**row(0), "content": "\ud800"}]))["reason"] == "payload_identity"


def test_mask_refuses_the_whole_object_with_counts_only() -> None:
    secret = "sk-" + "ant-" + "a" * 24  # pragma: allowlist secret
    fields = refusal(doc([row(0), row(1, f"x {secret}")]))
    assert fields["reason"] == "mask_tripwire" and fields["classes"] == {"ANTHROPIC_API_KEY": 1}
    assert secret not in json.dumps(fields)


def test_an_unknown_mask_profile_is_a_projection_defect() -> None:
    assert "write_time" in PROFILES
    with pytest.raises(TelemetryRequestError) as raised:
        prepare(doc([row(0)]), profile="no_such_profile")
    assert raised.value.status == 500 and raised.value.error_type == "projection_defect"


def test_spill_and_oversize_classification_and_the_spilled_row_passes_the_row_rules() -> None:
    big, huge = "x" * 70_000, "y" * (8 * 1024 * 1024 + 1)
    plan = prepare(doc([row(0, big), row(1, huge), row(2), row(3, big, external_ref="t#3")]))
    assert (plan.spilled, plan.omitted_oversize) == (2, 1) and len(plan.spills) == 1
    spill = plan.spills[0]
    assert spill.data == big.encode("utf-8") and spill.sha256 == sha(big) and spill.content_uri.endswith(sha(big))
    for request in plan.chunks:
        for _, rows in request.batches:
            assert all("content" not in r or r.get("content_uri") is None for r in rows)


def test_a_row_that_already_names_an_omission_is_not_reclassified() -> None:
    omitted = {
        **{k: v for k, v in row(0).items() if k != "content"},
        "content_omitted_reason": "withheld_by_policy",
        "content_sha256": sha(""),
        "content_bytes": 0,
    }
    plan = prepare(doc([omitted]))
    assert (plan.spilled, plan.omitted_oversize) == (0, 0)


def test_a_caller_content_uri_is_refused_as_request_grammar() -> None:
    fields = refusal(doc([row(0, content_uri="s3://x")]))
    assert fields["reason"] == "request_grammar" and fields["cause"] == "writer_derived" and fields["column"] == "content_uri"


def test_row_rule_and_run_binding_refusals() -> None:
    assert refusal(doc([row(0, event_kind="open")]))["reason"] == "row_rule"
    fields = refusal(doc([row(0), row(1, session_ref="litellm:gha:99/1/run/0")]))
    assert fields["reason"] == "run_binding" and fields["row"] == 1
    assert refusal(doc([row(0, session_ref="sess")]))["reason"] in ("row_rule", "run_binding")


def test_chunks_are_bounded_by_rows_and_inline_bytes_and_cover_every_row() -> None:
    rows = [row(i, f"v{i}") for i in range(core.MAX_CHUNK_ROWS + 5)]
    plan = prepare(doc(rows))
    sizes = [len(req.batches[0][1]) for req in plan.chunks]
    assert sizes == [core.MAX_CHUNK_ROWS, 5]
    chunk = "z" * 60_000
    fat = [row(i, chunk + str(i)) for i in range(80)]
    sizes = [len(req.batches[0][1]) for req in prepare(doc(fat)).chunks]
    assert sum(sizes) == 80 and len(sizes) > 1


def test_duplicate_rows_are_sent_and_counted_as_collapsed() -> None:
    plan = prepare(doc([row(0), row(0)]))
    assert plan.object_rows == 2 and plan.collapsed in (0, 1)


def test_check_content_integrity_direct_cases() -> None:
    rules = SPEC.rules
    good = row(0)
    check_content_integrity("telemetry_transcripts", good, rules)
    for over in ({"content_sha256": "0" * 64}, {"content_bytes": 1}):
        with pytest.raises(RowRuleError) as raised:
            check_content_integrity("telemetry_transcripts", {**good, **over}, rules)
        assert raised.value.rule == "integrity"
    assert "check_content_integrity" in row_rules.__all__


def test_a_48_mib_object_prepares_within_a_bounded_time() -> None:
    rows = [row(i, "w" * 60_000 + str(i)) for i in range(800)]
    body = doc(rows)
    assert len(body) > 45 * 1024 * 1024
    started = time.monotonic()
    plan = prepare(body)
    assert plan.object_rows == 800 and time.monotonic() - started < 60


def test_a_spec_without_a_payload_rule_is_a_projection_defect() -> None:
    bare = SimpleNamespace(rules=dataclasses.replace(SPEC.rules, content=None))
    with pytest.raises(TelemetryRequestError) as raised:
        core.prepare_staged(
            doc([row(0)]), run_id=RUN, run_attempt=ATTEMPT, job=JOB, spec=bare, mask_profile="write_time",
            tenant_id=TENANT, project_id=PROJECT, now=NOW,
        )  # fmt: skip
    assert (raised.value.status, raised.value.error_type) == (500, "projection_defect")


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (GateError("m", table="telemetry_transcripts", row=0, column="origin", reason="not_null"), "row_rule"),
        (GrainConflictError("m", table="telemetry_transcripts", row=0), "grain_conflict"),
        (TelemetryRequestError(500, "projection_defect", {}, "m"), "row_rule"),
    ],
)
def test_prepare_batch_failures_become_named_staged_refusals(
    monkeypatch: pytest.MonkeyPatch, error: Exception, reason: str
) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise error

    monkeypatch.setattr(core, "prepare_batch", boom)
    fields = refusal(doc([row(0)]))
    assert fields["reason"] == reason and "message" not in fields
