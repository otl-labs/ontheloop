"""Mirror test for src/common/ducklake_telemetry_staged_store.py (rec-6084; Decision 304 cl.1). Hand fakes, no botocore."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from src.common import ducklake_telemetry_staged_store as mod
from src.common.ducklake_telemetry_blobstore import BlobStoreAccessError, BlobStoreUnavailableError
from src.common.ducklake_telemetry_staged_store import (
    StagedStore,
    StagedTooLargeError,
    StagedUnreadableError,
    make_staging_store,
)
from src.telemetry.staging import STAGING_ROOT, staging_key
from tests.fixtures import object_ingest_guard as guard
from tests.fixtures.telemetry_blob_fakes import ClientErrorLike

ROOT = Path(__file__).resolve().parents[2]
KEY = staging_key("123456789", 1, "run", "route")
T = datetime(2026, 1, 2, tzinfo=timezone.utc)


class Body:
    def __init__(self, data: bytes) -> None:
        self.data, self.closed = data, False

    def read(self) -> bytes:
        return self.data

    def close(self) -> None:
        self.closed = True


class Client:
    def __init__(self, get: Any = None, pages: list[Any] | None = None) -> None:
        self.get, self.pages, self.calls = get, list(pages or []), []

    def get_object(self, **kwargs: Any) -> Any:
        self.calls.append(("get", kwargs))
        if isinstance(self.get, Exception):
            raise self.get
        return self.get

    def list_objects_v2(self, **kwargs: Any) -> Any:
        self.calls.append(("list", kwargs))
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page


class Denied(ClientErrorLike):
    def __init__(self, text: str) -> None:
        super().__init__("AccessDenied", 403)
        self.text = text

    def __str__(self) -> str:
        return self.text


def make(client: Client) -> StagedStore:
    return StagedStore(client, "bucket")


def test_read_returns_the_bytes_and_closes_the_body() -> None:
    body = Body(b"abc")
    client = Client({"Body": body, "ContentLength": 3})
    assert make(client).read_staged(KEY, 10) == b"abc" and body.closed
    assert client.calls == [("get", {"Bucket": "bucket", "Key": KEY})]


def test_read_refuses_an_object_over_the_cap_before_reading() -> None:
    body = Body(b"abc")
    with pytest.raises(StagedTooLargeError):
        make(Client({"Body": body, "ContentLength": 11})).read_staged(KEY, 10)
    assert body.closed
    with pytest.raises(StagedTooLargeError):
        make(Client({"Body": Body(b"x" * 11), "ContentLength": 0})).read_staged(KEY, 10)


def test_read_maps_missing_and_denied_to_unreadable_tokens() -> None:
    cases = (
        (ClientErrorLike("NoSuchKey", 404), "no_such_key"),
        (Denied("AccessDenied: explicit deny in a resource-based policy"), "explicit_resource_deny"),
        (Denied("AccessDenied: no identity-based policy"), "access_denied_other"),
    )
    for error, reason in cases:
        with pytest.raises(StagedUnreadableError) as raised:
            make(Client(error)).read_staged(KEY, 10)
        assert raised.value.reason == reason and "secret" not in str(raised.value)


def test_read_classifies_other_faults_and_body_faults() -> None:
    with pytest.raises(BlobStoreUnavailableError):
        make(Client(ClientErrorLike("SlowDown", 503))).read_staged(KEY, 10)

    class Broken(Body):
        def read(self) -> bytes:
            raise ClientErrorLike("SlowDown", 503)

    with pytest.raises(BlobStoreUnavailableError):
        make(Client({"Body": Broken(b""), "ContentLength": 1})).read_staged(KEY, 10)


def test_keys_outside_the_staging_root_are_refused() -> None:
    client = Client({"Body": Body(b""), "ContentLength": 0})
    for bad in ("telemetry-blobs/x", f"{STAGING_ROOT}/../x", 5):
        with pytest.raises(ValueError):
            make(client).read_staged(bad, 1)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            make(client).probe_staged(bad)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            make(client).list_staged(bad)  # type: ignore[arg-type]
    assert client.calls == []


def test_list_pages_and_stamps_naive_times_utc() -> None:
    prefix = f"{STAGING_ROOT}/"
    client = Client(
        pages=[
            {"Contents": [{"Key": "a", "LastModified": T}], "IsTruncated": True, "NextContinuationToken": "t1"},
            {"Contents": [{"Key": "b", "LastModified": T.replace(tzinfo=None)}], "IsTruncated": False},
            {},
        ]
    )
    assert make(client).list_staged(prefix) == [("a", T), ("b", T)]
    assert client.calls[1][1]["ContinuationToken"] == "t1"
    assert make(client).list_staged(prefix) == []


def test_list_failure_is_classified() -> None:
    with pytest.raises(BlobStoreAccessError):
        make(Client(pages=[ClientErrorLike("AccessDenied", 403)])).list_staged(f"{STAGING_ROOT}/")


def test_probe_tokens() -> None:
    body = Body(b"")
    assert make(Client({"Body": body})).probe_staged(KEY) == "readable" and body.closed
    assert make(Client({})).probe_staged(KEY) == "readable"
    assert make(Client(ClientErrorLike("NoSuchKey", 404))).probe_staged(KEY) == "no_such_key"
    assert make(Client(Denied("explicit deny in a resource-based policy"))).probe_staged(KEY) == "explicit_resource_deny"
    assert make(Client(Denied("other"))).probe_staged(KEY) == "access_denied_other"
    assert make(Client(RuntimeError("x"))).probe_staged(KEY) == "error"
    assert make(Client(ClientErrorLike("SlowDown", 503))).probe_staged(KEY) == "error"


def test_make_staging_store_parses_the_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "make_s3_client", lambda region: ("client", region))
    store = make_staging_store("s3://bkt/path", "eu-west-2")
    assert store._bucket == "bkt" and store._client == ("client", "eu-west-2")
    for bad in ("file://bkt/x", "s3://", "bkt"):
        with pytest.raises(ValueError):
            make_staging_store(bad, "r")


def test_guard_refuses_s3_calls_outside_their_named_functions(tmp_path: Path) -> None:
    clean = guard.violations(ROOT, [guard.STAGED_STORE])
    assert clean == []
    moved = tmp_path / guard.STAGED_STORE
    moved.parent.mkdir(parents=True)
    source = (ROOT / guard.STAGED_STORE).read_text(encoding="utf-8")
    moved.write_text(
        source.replace(
            "def probe_staged(self, key: str) -> str:",
            "def probe_staged(self, key: str) -> str:\n        self._client.get_object()",
        ),
        encoding="utf-8",
    )
    found = guard.violations(tmp_path, [guard.STAGED_STORE])
    assert len(found) == 1 and "probe_staged references get_object" in found[0]


def test_listed_keys_are_staging_key_strings_the_sweep_can_round_trip() -> None:
    keys = [staging_key("123456789", 2, "run-fallback", "code_reviewer"), staging_key("987654321", 1, "run", "plan_critic")]
    client = Client(pages=[{"Contents": [{"Key": k, "LastModified": T} for k in keys]}])
    listed = make(client).list_staged(f"{STAGING_ROOT}/")
    assert [k for k, _ in listed] == keys
    assert listed[0][0] == staging_key("123456789", 2, "run-fallback", "code_reviewer")
    assert all(k.startswith(f"{STAGING_ROOT}/") for k, _ in listed)
