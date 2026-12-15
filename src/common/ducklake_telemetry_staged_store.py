"""The staged-object half of the content_blobs port (rec-6084; Decision 304 cl.1): one object under transcript-staging/.

The telemetry writer reads exactly one staged object per ingest call (read_staged), under a key it built from run fields; it
never lists. list_staged and probe_staged are the sweep's operations (rec-6170, the CI branch role), kept here so one deploy
carries every boto3 call and Decision 293's one S3 location stays the blob store's make_s3_client. This module imports no
boto3: the client comes from make_staging_store. Errors are the blob store's types or the two staged ones, each carrying a
fixed token; an S3 message (it carries ARNs) is never echoed (Decision 101, Decision 290 cl.2).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.common.ducklake_telemetry_blobstore import (
    _classify,
    _error_shape,
    _is_forbidden,
    _is_missing,
    make_s3_client,
)
from src.telemetry.staging import STAGING_ROOT

NO_SUCH_KEY = "no_such_key"
EXPLICIT_DENY = "explicit_resource_deny"
ACCESS_DENIED_OTHER = "access_denied_other"
READABLE = "readable"
PROBE_ERROR = "error"
_RESOURCE_DENY = "explicit deny in a resource-based policy"


class StagedUnreadableError(Exception):
    """403 or 404 on the one object: missing and denied look alike to the caller (no ListBucket). reason is a fixed token."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"staged object unreadable ({reason})")
        self.reason = reason


class StagedTooLargeError(Exception):
    """The object's ContentLength is over the caller's cap; refused before the body is read."""


def _unreadable_reason(exc: Exception) -> str | None:
    if _is_missing(exc):
        return NO_SUCH_KEY
    if _is_forbidden(exc):
        return EXPLICIT_DENY if _RESOURCE_DENY in str(exc) else ACCESS_DENIED_OTHER
    return None


class StagedStore:
    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket
        self._root = STAGING_ROOT + "/"

    def _confined(self, key: str) -> str:
        if not isinstance(key, str) or not key.startswith(self._root) or ".." in key.split("/"):
            raise ValueError("key outside the staging root")
        return key

    def _get_staged(self, key: str) -> Any:
        return self._client.get_object(Bucket=self._bucket, Key=self._confined(key))

    def read_staged(self, key: str, cap: int) -> bytes:
        try:
            got = self._get_staged(key)
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001 -- classified; the message (a bucket/key/ARN) is dropped
            reason = _unreadable_reason(exc)
            if reason is not None:
                raise StagedUnreadableError(reason) from None
            raise _classify(exc) from None
        body = got["Body"]
        try:
            if int(got.get("ContentLength", 0) or 0) > cap:
                raise StagedTooLargeError("staged object over the cap")
            data: bytes = body.read()
        except StagedTooLargeError:
            raise
        except Exception as exc:  # noqa: BLE001 -- classified; the message is dropped
            raise _classify(exc) from None
        finally:
            _close(body)
        if len(data) > cap:
            raise StagedTooLargeError("staged object over the cap")
        return data

    def list_staged(self, prefix: str) -> list[tuple[str, datetime]]:
        """(key, aware-UTC last_modified) over every ListObjectsV2 page under prefix; any failed page raises."""
        found: list[tuple[str, datetime]] = []
        token: str | None = None
        while True:
            args: dict[str, Any] = {"Bucket": self._bucket, "Prefix": self._confined(prefix)}
            if token:
                args["ContinuationToken"] = token
            try:
                page = self._client.list_objects_v2(**args)
            except Exception as exc:  # noqa: BLE001 -- classified; the message is dropped
                raise _classify(exc) from None
            for item in page.get("Contents") or []:
                modified = item["LastModified"]
                found.append((str(item["Key"]), modified if modified.tzinfo else modified.replace(tzinfo=timezone.utc)))
            token = page.get("NextContinuationToken") if page.get("IsTruncated") else None
            if not token:
                return found

    def probe_staged(self, key: str) -> str:
        """readable | no_such_key | explicit_resource_deny | access_denied_other | error, from one get; the body is unread."""
        try:
            got = self._get_staged(key)
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001 -- a fixed token; the message is dropped
            if _error_shape(exc) == ("", 0):
                return PROBE_ERROR
            return _unreadable_reason(exc) or PROBE_ERROR
        _close(got.get("Body"))
        return READABLE


def _close(body: Any) -> None:
    closer = getattr(body, "close", None)
    if callable(closer):
        closer()


def make_staging_store(data_path: str, region: str) -> StagedStore:
    """A StagedStore on the bucket of data_path (s3://<bucket>/...), through the blob store's one S3 client factory."""
    scheme, _, rest = data_path.partition("://")
    bucket = rest.partition("/")[0]
    if scheme != "s3" or not bucket:
        raise ValueError("data_path must be s3://<bucket>/...")
    return StagedStore(make_s3_client(region), bucket)


__all__ = [
    "ACCESS_DENIED_OTHER",
    "EXPLICIT_DENY",
    "NO_SUCH_KEY",
    "PROBE_ERROR",
    "READABLE",
    "StagedStore",
    "StagedTooLargeError",
    "StagedUnreadableError",
    "make_staging_store",
]
