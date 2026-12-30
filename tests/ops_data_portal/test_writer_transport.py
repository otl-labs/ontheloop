"""Tests for the scripts/ops_portal/writer_transport.py DuckLake write transport: writer-URL
resolution, record projection, SigV4-signed POST, and the 5xx/idempotency retry policy.

Split out of the former tests/test_ops_data_portal.py monolith (rec-2709 Wave 3). _FakeResp and
_patch_writer_transport are single-consumer (TestDuckLakeTransportHelpers only) so they move
here verbatim rather than being hoisted to tests/fixtures/ (Wave 1 SINGLE-CONSUMER precedent).
"""

from __future__ import annotations

import json

import pytest

duckdb = pytest.importorskip("duckdb")

from scripts.ops_portal import writer_transport as _writer_transport_mod  # noqa: E402


class _FakeResp:
    """Minimal requests.Response stand-in for _ducklake_write transport tests."""

    def __init__(self, status_code: int, body: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._body = body or {}
        self.text = text

    def json(self) -> dict:
        return self._body


def _patch_writer_transport(monkeypatch, responses: list[_FakeResp], sleeps: list | None = None) -> list[dict]:
    """Install fake boto3 session / SigV4 / requests.post returning *responses* in order.

    Returns the list of JSON-decoded request bodies captured per POST.
    """
    import time

    import boto3
    import requests
    from botocore.auth import SigV4Auth

    class _Creds:
        access_key = "AK"
        secret_key = "SK"  # noqa: S105 -- fake fixture  # pragma: allowlist secret
        token = None

        def get_frozen_credentials(self):
            return self

    class _Session:
        def __init__(self, profile_name=None):
            pass

        def get_credentials(self):
            return _Creds()

    monkeypatch.setattr(boto3, "Session", _Session)
    monkeypatch.setattr(SigV4Auth, "add_auth", lambda self, req: None)
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s) if sleeps is not None else None)

    bodies: list[dict] = []
    seq = iter(responses)

    def _post(url, data=None, headers=None, timeout=None):
        bodies.append(json.loads(data))
        return next(seq)

    monkeypatch.setattr(requests, "post", _post)
    return bodies


class TestDuckLakeTransportHelpers:
    """Coverage for the DuckLake transport helpers: URL resolve, projection, SigV4 write, retry."""

    def test_resolve_writer_url_env(self, monkeypatch) -> None:
        import scripts.ops_data_portal as p

        monkeypatch.setenv("DUCKLAKE_WRITER_URL", "https://writer.example/")
        assert p._resolve_writer_url() == "https://writer.example"

    def test_resolve_writer_url_loud_fail(self, monkeypatch) -> None:
        import scripts.ops_data_portal as p
        import src.common.ducklake_reader_client as ir

        monkeypatch.delenv("DUCKLAKE_WRITER_URL", raising=False)
        monkeypatch.setattr("subprocess.run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
        # Patch at the source module so the lazy import inside _resolve_writer_url picks them up.
        monkeypatch.setattr(ir, "_resolve_function_url_via_ssm", lambda *a, **k: None)
        monkeypatch.setattr(ir, "_resolve_function_url_via_api", lambda *a, **k: None)
        with pytest.raises(RuntimeError, match="DUCKLAKE_WRITER_URL not set"):
            p._resolve_writer_url()

    def test_resolve_writer_url_api_fallback(self, monkeypatch) -> None:
        """When env + terraform are unavailable, the writer URL resolves via GetFunctionUrlConfig (CI case)."""
        import scripts.ops_data_portal as p
        import src.common.ducklake_reader_client as ir

        monkeypatch.delenv("DUCKLAKE_WRITER_URL", raising=False)
        monkeypatch.setattr("subprocess.run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
        # Patch at the source module so the lazy import inside _resolve_writer_url picks them up.
        monkeypatch.setattr(ir, "_resolve_function_url_via_ssm", lambda *a, **k: None)
        monkeypatch.setattr(ir, "_resolve_function_url_via_api", lambda name, **kw: "https://api.example/")
        assert p._resolve_writer_url() == "https://api.example"

    def test_resolve_writer_url_api_route(self, monkeypatch) -> None:
        """Under execute_api the only SSM name read is the ops/writer API route, never a Function URL."""
        import scripts.ops_data_portal as p
        import src.common.ducklake_reader_client as ir

        monkeypatch.delenv("DUCKLAKE_WRITER_URL", raising=False)
        monkeypatch.delenv("AWS_PROFILE", raising=False)
        monkeypatch.setenv("OTL_OPS_VERBS_TRANSPORT", "execute_api")
        seen: list[tuple[str, str | None]] = []

        def _ssm(name, profile=None, region=None):
            seen.append((name, profile))
            return "https://api.example/ops/writer" if name == "/agent-platform/ducklake/api_url/ops/writer" else None

        monkeypatch.setattr(ir, "_resolve_function_url_via_ssm", _ssm)
        monkeypatch.setattr(ir, "_resolve_function_url_via_api", lambda *a, **k: pytest.fail("GetFunctionUrlConfig used"))
        monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail("terraform used"))
        assert p._resolve_writer_url() == "https://api.example/ops/writer"
        assert [n for n, _ in seen] == ["/agent-platform/ducklake/api_url/ops/writer"]
        assert seen[0][1] == "agent_platform"

        monkeypatch.setattr(ir, "_resolve_function_url_via_ssm", lambda *a, **k: None)
        with pytest.raises(RuntimeError, match="/agent-platform/ducklake/api_url/ops/writer"):
            p._resolve_writer_url()

    def test_ducklake_write_signs_for_the_url_scope(self, monkeypatch) -> None:
        from botocore.auth import SigV4Auth

        import scripts.ops_data_portal as p

        scopes: list[tuple[str, str]] = []
        for url, expected in (
            ("https://abc123.execute-api.eu-west-2.amazonaws.com/v1/ops/writer", ("execute-api", "eu-west-2")),
            ("https://abc123.lambda-url.eu-west-2.on.aws/", ("lambda", "eu-west-2")),
        ):
            monkeypatch.setenv("DUCKLAKE_WRITER_URL", url)
            _patch_writer_transport(monkeypatch, [_FakeResp(200, {"ok": True})])
            real_init = SigV4Auth.__init__

            def _init(self, creds, service, region, _real=real_init):
                scopes.append((service, region))
                _real(self, creds, service, region)

            monkeypatch.setattr(SigV4Auth, "__init__", _init)
            p._ducklake_write("ops_recommendations", {"id": "rec-1", "status": "open"}, action="write_ops")
            assert scopes[-1] == expected

    def test_project_ops_record_drops_derived_and_unknown(self) -> None:
        import scripts.ops_data_portal as p

        rec = {
            "id": "rec-1",
            "status": "open",
            "title": "t",
            "ulid": "01X",  # derived -> dropped
            "created_timestamp": "2026-01-01",  # derived -> dropped
            "last_updated_timestamp": "2026-01-01",  # derived -> dropped
            "date": "2026-01-01",  # unknown -> dropped
        }
        projected = p._project_ops_record("ops_recommendations", rec)
        assert "ulid" not in projected and "created_timestamp" not in projected and "date" not in projected
        assert projected["id"] == "rec-1" and projected["status"] == "open" and projected["title"] == "t"

    def test_ducklake_write_sigv4_success(self, monkeypatch) -> None:
        import scripts.ops_data_portal as p

        monkeypatch.setenv("DUCKLAKE_WRITER_URL", "https://writer.example/")
        bodies = _patch_writer_transport(monkeypatch, [_FakeResp(200, {"ok": True, "key": "rec-1"})])

        out = p._ducklake_write("ops_recommendations", {"id": "rec-1", "status": "open"}, action="write_ops")
        assert out["ok"] is True
        assert bodies[0]["action"] == "write_ops"
        assert bodies[0]["table"] == "ops_recommendations"
        assert "idempotency_ulid" not in bodies[0]

    def test_ducklake_write_sends_the_body_sha256(self, monkeypatch) -> None:
        import hashlib
        import types

        import boto3
        import requests

        import scripts.ops_data_portal as p

        creds = types.SimpleNamespace(access_key="AK", secret_key="SK", token=None)  # pragma: allowlist secret
        creds.get_frozen_credentials = lambda: creds
        session = types.SimpleNamespace(get_credentials=lambda: creds)
        monkeypatch.setattr(boto3, "Session", lambda profile_name=None: session)
        monkeypatch.setenv("DUCKLAKE_WRITER_URL", "https://abc123.execute-api.eu-west-2.amazonaws.com/v1/ops/writer")
        seen: list[tuple[bytes, dict]] = []

        def _post(url, data=None, headers=None, timeout=None):
            seen.append((data, dict(headers)))
            return _FakeResp(200, {"ok": True})

        monkeypatch.setattr(requests, "post", _post)
        p._ducklake_write("ops_recommendations", {"id": "rec-1", "status": "open"}, action="write_ops")
        body, headers = seen[0]
        assert headers["X-Amz-Content-Sha256"] == hashlib.sha256(body.encode("utf-8")).hexdigest()
        assert "x-amz-content-sha256" in headers["Authorization"].split("SignedHeaders=")[1].split(",")[0]

    def test_ducklake_write_carries_idempotency_ulid(self, monkeypatch) -> None:
        """When the caller passes idempotency_ulid it is included in the request payload."""
        import scripts.ops_data_portal as p

        monkeypatch.setenv("DUCKLAKE_WRITER_URL", "https://writer.example/")
        bodies = _patch_writer_transport(monkeypatch, [_FakeResp(200, {"key": "rec-9"})])

        out = p._ducklake_write(
            "ops_recommendations", {"status": "open", "title": "t"}, action="file_ops", idempotency_ulid="abc123"
        )
        assert out["key"] == "rec-9"
        assert bodies[0]["idempotency_ulid"] == "abc123"
        assert bodies[0]["action"] == "file_ops"

    def test_ducklake_write_referential_409_maps_to_runtimeerror(self, monkeypatch) -> None:
        import scripts.ops_data_portal as p

        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: "https://w.example")
        _patch_writer_transport(monkeypatch, [_FakeResp(409, text="absent")])
        with pytest.raises(RuntimeError, match="referential"):
            p._ducklake_write("ops_recommendations", {"id": "rec-x", "status": "closed"}, action="update_ops")

    def test_ducklake_write_schema_422_maps_to_valueerror(self, monkeypatch) -> None:
        import scripts.ops_data_portal as p

        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: "https://w.example")
        _patch_writer_transport(monkeypatch, [_FakeResp(422, text="bad field")])
        with pytest.raises(ValueError, match="schema-gate"):
            p._ducklake_write("ops_recommendations", {"id": "rec-1", "status": "open"}, action="write_ops")

    def test_ducklake_write_transient_503_retries_when_idempotent(self, monkeypatch) -> None:
        """A 503 (Neon cold-resume) retries when idempotency_ulid is set; the retry consumes the 200."""
        import scripts.ops_data_portal as p

        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: "https://w.example")
        sleeps: list = []
        bodies = _patch_writer_transport(
            monkeypatch,
            [_FakeResp(503, text="cold"), _FakeResp(200, {"key": "rec-77"})],
            sleeps=sleeps,
        )

        out = p._ducklake_write(
            "ops_recommendations", {"status": "open", "title": "t"}, action="file_ops", idempotency_ulid="u1"
        )
        assert out["key"] == "rec-77"
        assert len(bodies) == 2  # exactly one retry
        assert len(sleeps) == 1  # backed off once
        assert bodies[0] == bodies[1]  # the retried request is the identical idempotent payload

    def test_ducklake_write_transient_503_no_retry_without_idempotency(self, monkeypatch) -> None:
        """A non-idempotent write (write_ops without ULID is caller-keyed but file-path-unsafe) fails fast."""
        import scripts.ops_data_portal as p

        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: "https://w.example")
        bodies = _patch_writer_transport(monkeypatch, [_FakeResp(503, text="cold")])

        with pytest.raises(RuntimeError, match="HTTP 503"):
            p._ducklake_write("ops_recommendations", {"id": "rec-1", "status": "open"}, action="write_ops")
        assert len(bodies) == 1  # no retry attempted

    def test_ducklake_write_update_ops_retries_transient(self, monkeypatch) -> None:
        """update_ops is idempotent by id, so transient 5xx retries even without a ULID."""
        import scripts.ops_data_portal as p

        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: "https://w.example")
        sleeps: list = []
        bodies = _patch_writer_transport(
            monkeypatch, [_FakeResp(502, text="cold"), _FakeResp(200, {"ok": True})], sleeps=sleeps
        )

        out = p._ducklake_write("ops_recommendations", {"id": "rec-1", "status": "closed"}, action="update_ops")
        assert out == {"ok": True}
        assert len(bodies) == 2

    def test_ducklake_write_transient_exhausts_after_three_attempts(self, monkeypatch) -> None:
        """Three transient failures exhaust the retry budget and raise loudly."""
        import scripts.ops_data_portal as p

        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: "https://w.example")
        bodies = _patch_writer_transport(
            monkeypatch,
            [_FakeResp(503, text="cold")] * 3,
            sleeps=[],
        )

        with pytest.raises(RuntimeError, match="HTTP 503"):
            p._ducklake_write(
                "ops_recommendations", {"status": "open", "title": "t"}, action="file_ops", idempotency_ulid="u2"
            )
        assert len(bodies) == 3

    def test_ducklake_write_untyped_failure_names_api_cause(self, monkeypatch) -> None:
        """A final untyped failure over the API names the access-log cause; a 409 never looks it up."""
        import scripts.ops_data_portal as p

        monkeypatch.setattr(
            _writer_transport_mod,
            "_resolve_writer_url",
            lambda *a, **k: "https://abcde12345.execute-api.eu-west-2.amazonaws.com/live/ops/writer",
        )
        seen: list = []
        monkeypatch.setattr(
            "src.common.ducklake_reader_retry.api_explainer",
            lambda service, region, session: lambda ids, started: seen.append(list(ids)) or "CAUSE-LINE",
        )
        resps = []
        for i in range(3):
            resp = _FakeResp(503, text='{"message": "Service Unavailable"}')
            resp.headers = {"x-amzn-RequestId": f"00000000-0000-0000-0000-00000000000{i}"}
            resps.append(resp)
        _patch_writer_transport(monkeypatch, resps, sleeps=[])
        with pytest.raises(RuntimeError, match=r"HTTP 503.*; CAUSE-LINE"):
            p._ducklake_write("ops_recommendations", {"status": "open"}, action="file_ops", idempotency_ulid="u3")
        assert seen == [[f"00000000-0000-0000-0000-00000000000{i}" for i in range(3)]]

        conflict = _FakeResp(409, text="no such rec")
        conflict.headers = {"x-amzn-RequestId": "00000000-0000-0000-0000-000000000009"}
        _patch_writer_transport(monkeypatch, [conflict], sleeps=[])
        with pytest.raises(RuntimeError, match="referential failure"):
            p._ducklake_write("ops_recommendations", {"id": "rec-1"}, action="update_ops")
        assert len(seen) == 1

        long_typed = _FakeResp(500, text=json.dumps({"error_type": "unmapped", "detail": "x" * 600}))
        long_typed.headers = {"x-amzn-RequestId": "00000000-0000-0000-0000-000000000008"}
        _patch_writer_transport(monkeypatch, [long_typed], sleeps=[])
        with pytest.raises(RuntimeError, match="HTTP 500") as info:
            p._ducklake_write("ops_recommendations", {"status": "open"}, action="file_ops")
        assert "CAUSE-LINE" not in str(info.value) and len(seen) == 1


class TestCiRcaSmokeSink:
    """The CI RCA smoke dry-run sink (rec-5493): writes one projected line locally, never reaches the writer."""

    @staticmethod
    def _armed(monkeypatch, tmp_path, smoke_id: str = "smoke-77"):
        import boto3
        import requests

        sink = tmp_path / "sink.jsonl"
        monkeypatch.setenv("CI_RCA_SMOKE_SINK", str(sink))
        monkeypatch.setenv("CI_RCA_SMOKE_ID", smoke_id)
        monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("requests.post reached"))
        monkeypatch.setattr(boto3, "Session", lambda *a, **k: pytest.fail("boto3 reached"))
        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: pytest.fail("writer URL resolved"))
        return sink

    def test_file_rec_writes_one_projected_line_and_returns_the_smoke_id(self, monkeypatch, tmp_path) -> None:
        import scripts.ops_data_portal as p

        sink = self._armed(monkeypatch, tmp_path)
        out = p._ducklake_write("ops_recommendations", {"status": "open", "title": "t", "stray": 1}, action="file_ops")
        assert out == {"key": "smoke-77"}
        line = json.loads(sink.read_text(encoding="utf-8"))
        assert line["action"] == "file_ops"
        assert line["table"] == "ops_recommendations"
        assert line["record"]["title"] == "t"
        assert "stray" not in line["record"]

    @pytest.mark.parametrize("var", ["CI_RCA_SMOKE_SINK", "CI_RCA_SMOKE_ID"])
    def test_one_variable_alone_raises(self, monkeypatch, tmp_path, var) -> None:
        import scripts.ops_data_portal as p

        self._armed(monkeypatch, tmp_path)
        monkeypatch.delenv(var)
        with pytest.raises(RuntimeError, match="both be set"):
            p._ducklake_write("ops_recommendations", {"title": "t"}, action="file_ops")

    @pytest.mark.parametrize(
        ("smoke_id", "action", "table"),
        [
            ("smoke-x", "file_ops", "ops_recommendations"),
            ("rec-1", "file_ops", "ops_recommendations"),
            ("smoke-77", "update_ops", "ops_recommendations"),
            ("smoke-77", "write_ops", "ops_recommendations"),
            ("smoke-77", "file_ops", "ops_decisions"),
        ],
    )
    def test_every_other_shape_raises(self, monkeypatch, tmp_path, smoke_id, action, table) -> None:
        import scripts.ops_data_portal as p

        sink = self._armed(monkeypatch, tmp_path, smoke_id)
        with pytest.raises(RuntimeError, match="smoke sink refuses"):
            p._ducklake_write(table, {"title": "t"}, action=action)
        assert not sink.exists()

    def test_both_unset_takes_the_writer_path(self, monkeypatch) -> None:
        import scripts.ops_data_portal as p

        monkeypatch.delenv("CI_RCA_SMOKE_SINK", raising=False)
        monkeypatch.delenv("CI_RCA_SMOKE_ID", raising=False)
        monkeypatch.setattr(_writer_transport_mod, "_resolve_writer_url", lambda *a, **k: "https://w.example")
        bodies = _patch_writer_transport(monkeypatch, [_FakeResp(200, {"key": "rec-9"})])
        out = p._ducklake_write("ops_recommendations", {"status": "open", "title": "t"}, action="file_ops")
        assert out == {"key": "rec-9"}
        assert len(bodies) == 1


class TestClosingRecordTransport:
    """update_rec's closing record travels beside the row, and the writer's refusal comes back as the gate's own errors."""

    def _write(self, monkeypatch, response: _FakeResp, **kwargs) -> list[dict]:
        monkeypatch.setenv("DUCKLAKE_WRITER_URL", "https://writer.example")
        bodies = _patch_writer_transport(monkeypatch, [response])
        self.bodies = bodies
        _writer_transport_mod._ducklake_write("ops_recommendations", {"id": "rec-1"}, action="update_ops", **kwargs)
        return bodies

    def test_the_record_and_sha_are_sent_only_when_supplied(self, monkeypatch) -> None:
        record = {"rec_id": "rec-1", "verdict": "holds"}
        (sent,) = self._write(monkeypatch, _FakeResp(200, {"ok": True}), closure_record=record, closing_sha="a" * 40)
        assert (sent["closure_record"], sent["closing_sha"]) == (record, "a" * 40)
        assert sent["record"] == {"id": "rec-1"}
        (plain,) = self._write(monkeypatch, _FakeResp(200, {"ok": True}))
        assert not {"closure_record", "closing_sha"} & set(plain)

    def test_update_rec_hands_its_record_to_the_writer(self, monkeypatch) -> None:
        import scripts.ops_data_portal as p
        from scripts.ops_portal.closure_basis import attested_record_for
        from tests.fixtures.ops_rec_rows import reader_rec_row

        monkeypatch.setattr(p, "_fetch_rec_from_reader", lambda *a, **k: reader_rec_row(id="rec-1"))
        monkeypatch.setattr(p, "_sync_table", lambda *a, **k: None)
        calls: list[dict] = []
        monkeypatch.setattr(p, "_ducklake_write", lambda table, record, **kw: calls.append(kw) or {"ok": True})
        record = attested_record_for("rec-1", "ok-1", "satisfied")
        p.update_rec("rec-1", {"status": "closed", "resolution": "r"}, acceptance_verdict=record)
        assert (calls[0]["closure_record"], calls[0]["closing_sha"]) == (record, None)

    @pytest.mark.parametrize("held", [True, False])
    def test_a_refused_record_raises_the_gates_own_error(self, monkeypatch, held: bool) -> None:
        from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused, AwaitingProofRefused

        body = {"ok": False, "error_type": "closure_record", "awaiting_proof": held, "error": "rec-1: why " + "x" * 500}
        with pytest.raises(AcceptanceVerdictRefused, match="rec-1: why x{500}") as refused:
            self._write(monkeypatch, _FakeResp(422, body, json.dumps(body)))
        assert isinstance(refused.value, AwaitingProofRefused) == held
        assert len(self.bodies) == 1

    @pytest.mark.parametrize("text", ["not json", "[]", '{"error_type": "row_rule"}'])
    def test_any_other_422_stays_a_schema_rejection(self, monkeypatch, text: str) -> None:
        from scripts.ops_portal.closure_gate import AcceptanceVerdictRefused

        with pytest.raises(ValueError, match="schema-gate rejection") as rejected:
            self._write(monkeypatch, _FakeResp(422, None, text))
        assert not isinstance(rejected.value, AcceptanceVerdictRefused)
