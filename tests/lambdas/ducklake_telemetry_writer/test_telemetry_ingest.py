"""Mirror test for ingest_staged_transcripts: the real handler, edge and append adapter over the in-memory fakes."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

import pytest

from src.common import ducklake_telemetry_blobs as blobs_core
from src.common.ducklake_telemetry_blobstore import BlobStoreUnavailableError
from src.common.ducklake_telemetry_staged_store import StagedTooLargeError, StagedUnreadableError
from src.lambdas.ducklake_telemetry_writer import handler as h
from src.lambdas.ducklake_telemetry_writer import telemetry_ingest as ingest
from src.telemetry.staging import BODY_CAP_BYTES, staging_key
from tests.fixtures.telemetry_append_fakes import LiveFake, transcript_row
from tests.fixtures.telemetry_blob_fakes import MemoryBlobStore

ACCOUNT = "acct-under-test"
USER_ARN = "arn:aws:sts::acct-under-test:assumed-role/Some/secret-session"
RUN = "12345678901"
PROJECT = "repo:example"
PROJECT_ID = "01C00000000000000000000001"


class PutStore(MemoryBlobStore):
    def __init__(self) -> None:
        super().__init__()
        self.puts: list[str] = []
        self.error: Exception | None = None
        self.skip = False

    def put_blob(self, content_uri: str, data: bytes, sha_hex: str) -> None:
        if self.error is not None:
            raise self.error
        self.puts.append(content_uri)
        if not self.skip:
            assert hashlib.sha256(data).hexdigest() == sha_hex
            self.blobs[content_uri] = data


class StubStaged:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.reads: list[tuple[str, int]] = []
        self.error: Exception | None = None

    def read_staged(self, key: str, cap: int) -> bytes:
        self.reads.append((key, cap))
        if self.error is not None:
            raise self.error
        return self.objects[key]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def row(index: int, content: str = "hello", run: str = RUN, attempt: int = 1, job: str = "run", **over: Any) -> dict[str, Any]:
    fields = {
        "producer": "litellm",
        "session_ref": f"litellm:gha:{run}/{attempt}/{job}/0",
        "external_ref": f"t#{index}",
        "entity_ref": f"t#{index}",
        "content": content,
        "content_sha256": sha(content),
        "content_bytes": len(content.encode("utf-8")),
    }
    return transcript_row(**{**fields, **over})


def document(rows: list[dict[str, Any]], **over: Any) -> bytes:
    doc = {
        "producer": "litellm",
        "producer_version": "litellm-2",
        "parser_version": 2,
        "batches": [{"table": "telemetry_transcripts", "rows": rows}],
        "diagnostics": {"events": len(rows)},
    }
    return json.dumps({**doc, **over}).encode("utf-8")


def call(**over: Any) -> tuple[int, dict[str, Any]]:
    payload = {
        "action": "ingest_staged_transcripts",
        "project_ref": PROJECT,
        "run_id": RUN,
        "run_attempt": 1,
        "job": "run",
        "route": "code_reviewer",
        **over,
    }
    event = {
        "body": json.dumps(payload),
        "isBase64Encoded": False,
        "requestContext": {"authorizer": {"iam": {"accountId": ACCOUNT, "userArn": USER_ARN}}},
    }
    response = h.handler(event)
    return response["statusCode"], json.loads(response["body"])


class Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.live = LiveFake().activate(monkeypatch)
        monkeypatch.setenv("TELEMETRY_DATA_PATH", "s3://example-lake/ducklake/")
        self.live.register(PROJECT, PROJECT_ID)
        self.blobs = PutStore()
        monkeypatch.setattr(h, "_BLOB_STORE", self.blobs)
        self.staged = StubStaged()
        monkeypatch.setitem(ingest._STORE, "store", self.staged)
        self.monkeypatch = monkeypatch

    def stage(self, body: bytes, run: str = RUN, attempt: int = 1, job: str = "run", route: str = "code_reviewer") -> None:
        self.staged.objects[staging_key(run, attempt, job, route)] = body

    def call(self, **over: Any) -> tuple[int, dict[str, Any]]:
        return call(**over)

    def stored(self) -> int:
        return sum(1 for key in self.live.stored if key[1] == "telemetry_transcripts")


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(monkeypatch)


def test_ingest_appends_inline_rows_and_a_reingest_collapses(rig: Rig) -> None:
    rig.stage(document([row(0), row(1, content="world")]))
    status, body = rig.call()
    assert status == 200 and body["ok"] is True and body["complete"] is True
    assert body["tables"]["telemetry_transcripts"] == {"submitted": 2, "collapsed": 0, "inserted": 2}
    assert (body["spilled"], body["omitted_oversize"], body["diagnostics"]) == (0, 0, {"events": 2})
    assert rig.stored() == 2 and rig.staged.reads == [(staging_key(RUN, 1, "run", "code_reviewer"), BODY_CAP_BYTES)]
    again_status, again = rig.call()
    assert again_status == 200 and again["tables"]["telemetry_transcripts"]["inserted"] == 0 and rig.stored() == 2


def test_ingest_spills_a_large_payload_and_marks_an_oversize_one(rig: Rig) -> None:
    big = "x" * 70_000
    huge = "y" * (8 * 1024 * 1024 + 1)
    rig.stage(document([row(0, content=big), row(1, content=huge, session_ref=row(0)["session_ref"]), row(2)]))
    status, body = rig.call()
    assert status == 200 and (body["spilled"], body["omitted_oversize"]) == (1, 1)
    assert len(rig.blobs.puts) == 1 and next(iter(rig.blobs.blobs.values())) == big.encode("utf-8")
    assert sum(1 for r in rig.live.reprs.values() if r.get("content_uri")) == 1
    stored = [v for k, v in rig.live.stored.items() if k[1] == "telemetry_transcripts"]
    assert sorted(v.get("content_omitted_reason") or "" for v in stored) == ["", "", "oversize"]
    again_status, again = rig.call()
    assert again_status == 200 and again["tables"]["telemetry_transcripts"]["inserted"] == 0


def test_ingest_refuses_rows_whose_run_does_not_match_the_key(rig: Rig) -> None:
    rig.stage(document([row(0), row(1, run="99999999999")]))
    status, body = rig.call()
    assert (status, body["error_type"], body["reason"]) == (422, "staged_invalid", "run_binding")
    assert rig.stored() == 0 and rig.blobs.puts == []
    rig.stage(document([row(0, attempt=2)]))
    assert rig.call()[1]["reason"] == "run_binding"
    rig.stage(document([row(0, job="run-fallback")]))
    assert rig.call()[1]["reason"] == "run_binding"
    rig.stage(document([row(0, session_ref=f"litellm:gha:{RUN}/1/run/0x")]))
    assert rig.call()[1]["reason"] == "run_binding"
    assert rig.stored() == 0


def test_ingest_reads_the_declared_staged_mask_rule(rig: Rig) -> None:
    secret = "sk-" + "ant-" + "a" * 24  # pragma: allowlist secret
    rig.stage(document([row(0, content=f"token {secret}")]))
    status, body = rig.call()
    assert (status, body["error_type"], body["reason"]) == (422, "staged_invalid", "mask_tripwire")
    assert body["classes"] == {"ANTHROPIC_API_KEY": 1} and secret not in json.dumps(body) and rig.stored() == 0
    semantics = copy.deepcopy(h.load_field_semantics())
    del semantics["ops_tables"]["telemetry_transcripts"]["staged_path_rules"]
    rig.monkeypatch.setattr(h, "load_field_semantics", lambda: semantics)
    rig.stage(document([row(0)]))
    status, body = rig.call()
    assert (status, body["error_type"]) == (500, "projection_defect")


def test_ingest_refuses_the_whole_object_for_each_named_reason(rig: Rig) -> None:
    cases = [
        (b"not json", "envelope"),
        (document([row(0)], extra=1), "envelope"),
        (document([row(0)], producer="claude_code"), "producer"),
        (document([row(0, producer="claude_code")]), "producer"),
        (document([row(0, content_sha256="0" * 64)]), "payload_identity"),
        (document([row(0, content_bytes=99)]), "payload_identity"),
        (document([row(0, content_uri="x")]), "request_grammar"),
        (document([row(0, event_kind="open")]), "row_rule"),
        (document([row(0), row(0, content="other", session_ref=row(0)["session_ref"])]), "grain_conflict"),
    ]
    for body, reason in cases:
        rig.stage(body)
        status, answer = rig.call()
        assert (status, answer["error_type"], answer["reason"]) == (422, "staged_invalid", reason), reason
        assert rig.stored() == 0 and rig.blobs.puts == []


def test_ingest_checks_every_chunk_before_the_first_write(rig: Rig) -> None:
    rows = [row(i) for i in range(2001)]
    rows[2000] = row(2000, event_kind="open")
    rig.stage(document(rows))
    status, body = rig.call()
    assert (status, body["reason"], body["row"]) == (422, "row_rule", 2000) and rig.stored() == 0


def test_ingest_sends_every_row_in_chunks_of_at_most_2000(rig: Rig) -> None:
    rig.stage(document([row(i) for i in range(2001)]))
    status, body = rig.call()
    assert status == 200 and body["complete"] is True
    assert body["tables"]["telemetry_transcripts"] == {"submitted": 2001, "collapsed": 0, "inserted": 2001}


def test_ingest_stops_between_chunks_on_the_time_margin(rig: Rig) -> None:
    rig.stage(document([row(i) for i in range(2001)]))
    rig.monkeypatch.setattr(ingest, "_out_of_time", lambda stats: True)
    status, body = rig.call()
    assert status == 200 and body["complete"] is False
    assert body["tables"]["telemetry_transcripts"]["inserted"] == 2000 and rig.stored() == 2000
    rig.monkeypatch.undo()


def test_handler_sets_deadline_from_remaining_time(rig: Rig) -> None:
    seen: list[Any] = []
    rig.monkeypatch.setattr(ingest, "_out_of_time", lambda stats: seen.append(stats.deadline_ms) or True)

    class Context:
        def get_remaining_time_in_millis(self) -> int:
            return 1000

    rig.stage(document([row(i) for i in range(2001)]))
    event = {
        "body": json.dumps(
            {
                "action": "ingest_staged_transcripts",
                "project_ref": PROJECT,
                "run_id": RUN,
                "run_attempt": 1,
                "job": "run",
                "route": "code_reviewer",
            }
        ),
        "requestContext": {"authorizer": {"iam": {"accountId": ACCOUNT, "userArn": USER_ARN}}},
    }
    response = h.handler(event, Context())
    assert json.loads(response["body"])["complete"] is False
    assert seen and isinstance(seen[0], int) and seen[0] > 0


def test_ingest_out_of_time_reads_the_deadline() -> None:
    import time

    class Stats:
        deadline_ms = None

    assert ingest._out_of_time(Stats()) is False
    Stats.deadline_ms = int(time.time() * 1000) + 10 * ingest.SAFETY_MARGIN_MS
    assert ingest._out_of_time(Stats()) is False
    Stats.deadline_ms = int(time.time() * 1000) + 1
    assert ingest._out_of_time(Stats()) is True


def test_ingest_validates_the_request_before_any_read(rig: Rig) -> None:
    bad = [
        {"run_id": "12ab"},
        {"run_id": 5},
        {"run_attempt": 0},
        {"run_attempt": True},
        {"run_attempt": "1"},
        {"job": "other"},
        {"route": "../x"},
        {"project_ref": ""},
        {"project_ref": 3},
        {"route": "bad\x00"},
        {"unknown": 1},
    ]
    for over in bad:
        status, body = rig.call(**over)
        assert (status, body["error_type"]) == (400, "bad_request"), over
    event_body = {"action": "ingest_staged_transcripts", "project_ref": PROJECT, "run_id": RUN, "run_attempt": 1, "job": "run"}
    event = {
        "body": json.dumps(event_body),
        "requestContext": {"authorizer": {"iam": {"accountId": ACCOUNT, "userArn": USER_ARN}}},
    }
    assert json.loads(h.handler(event)["body"])["field"] == "route"
    assert rig.staged.reads == []


def test_ingest_is_refused_on_the_smoke_twin_before_any_s3_call(rig: Rig) -> None:
    rig.monkeypatch.setenv("TELEMETRY_DATA_PATH", h.rt.SMOKE_DATA_PATH)
    status, body = rig.call()
    assert (status, body["error_type"]) == (403, "staging_disabled") and rig.staged.reads == []


def test_ingest_needs_a_tenant_and_a_registered_project(rig: Rig) -> None:
    rig.stage(document([row(0)]))
    status, body = rig.call(project_ref="repo:unregistered")
    assert (status, body["error_type"], body["retryable"]) == (409, "project_unregistered", True)
    rig.monkeypatch.setattr(h.actions.reg, "lookup_tenant", lambda con, kind, ref, semantics=None: None)
    h.actions.reg.clear_telemetry_caches()
    status, body = rig.call()
    assert (status, body["error_type"]) == (403, "tenant_unresolved")


def test_ingest_maps_the_staged_store_errors_value_free(rig: Rig) -> None:
    rig.staged.error = StagedUnreadableError("no_such_key")
    status, body = rig.call()
    assert (status, body["error_type"]) == (404, "staged_unreadable") and "no_such_key" in body["error"]
    rig.staged.error = StagedTooLargeError("over")
    status, body = rig.call()
    assert (status, body["error_type"]) == (413, "staged_too_large")
    assert "example-lake" not in json.dumps(body) and "transcript-staging" not in json.dumps(body)


def test_ingest_maps_the_blob_store_answers(rig: Rig) -> None:
    rig.stage(document([row(0, content="z" * 70_000)]))
    rig.blobs.error = BlobStoreUnavailableError("slow")
    status, body = rig.call()
    assert (status, body["error_type"]) == (503, "blob_store_unavailable") and rig.stored() == 0
    rig.blobs.error = None
    rig.blobs.skip = True
    status, body = rig.call()
    assert (status, body["error_type"]) == (422, "blob_not_verified") and rig.stored() == 0


def test_ingest_response_and_log_carry_counts_and_tokens_only(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    secret_text = "private words"  # pragma: allowlist secret
    rig.stage(document([row(0, content=secret_text)]))
    status, body = rig.call()
    out = capsys.readouterr().out
    line = json.loads(next(ln for ln in out.splitlines() if '"verb":"ingest_staged_transcripts"' in ln))
    assert status == 200 and secret_text not in json.dumps(body) and secret_text not in out
    assert line["run_id"] == RUN and isinstance(line["run_id"], str)
    assert (line["run_attempt"], line["job"], line["route"], line["complete"]) == (1, "run", "code_reviewer", True)
    assert (line["object_rows"], line["collapsed"], line["spilled"], line["omitted_oversize"]) == (1, 0, 0, 0)
    assert line["tables"] == {"telemetry_transcripts": {"submitted": 1, "inserted": 1}} and "_aws" not in line
    assert "deadline_ms" not in line and "export" not in line


def test_staged_keys_are_confined_and_spill_uris_use_the_blob_root(rig: Rig) -> None:
    rig.stage(document([row(0, content="w" * 70_000)]))
    assert rig.call()[0] == 200
    uri = rig.blobs.puts[0]
    assert uri.startswith(f"{'01ARZ3NDEKTSV4RRFFQ69G5FAV'}/{PROJECT_ID}/") and uri.endswith(sha("w" * 70_000))
    assert blobs_core.TRANSCRIPTS == "telemetry_transcripts"


def test_the_staged_store_is_built_once_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(ingest._STORE, "store", raising=False)
    monkeypatch.delenv("TELEMETRY_DATA_PATH", raising=False)
    monkeypatch.setenv("AWS_REGION", "eu-west-2")
    with pytest.raises(ingest.TelemetryRequestError) as raised:
        ingest._staged_store()
    assert (raised.value.status, raised.value.error_type) == (500, "telemetry_env_unset")
    built: list[tuple[str, str]] = []
    monkeypatch.setenv("TELEMETRY_DATA_PATH", "s3://example-lake/x/")
    monkeypatch.setattr(ingest, "make_staging_store", lambda path, region: built.append((path, region)) or object())
    first = ingest._staged_store()
    assert ingest._staged_store() is first and built == [("s3://example-lake/x/", "eu-west-2")]
    monkeypatch.delitem(ingest._STORE, "store")
